"""Thin GitHub REST API client for commit listing and detail retrieval.

Only the endpoints we actually need are wrapped. The client handles
authentication, pagination, and rate-limit waits, but does not retry
arbitrary failures: errors surface as :class:`GitHubError` so the caller can
decide.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Iterator

import requests

from . import config
from .diff_parser import parse_file_patch
from .logger import get_logger
from .models import Commit, FileDiff

log = get_logger()

API_ROOT = "https://api.github.com"
PER_PAGE = 100
RATE_LIMIT_PAUSE_THRESHOLD = 10
# Workers for parallel commit-detail fetching. 4 keeps us well under
# GitHub's secondary rate limit (900 points/min) even when running
# multiple detector sessions concurrently.
PARALLEL_WORKERS = 4


class GitHubError(RuntimeError):
    """Raised when the GitHub API returns an unrecoverable error."""


class GitHubClient:
    """Authenticated client for the few endpoints this project needs."""

    def __init__(self, token: str, session: requests.Session | None = None) -> None:
        if not token:
            raise ValueError("GitHub token is required (set GITHUB_TOKEN)")
        self._session = session or requests.Session()
        self._session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "tcc-v2-missnullcheck-detector",
            }
        )
        # Protects _last_rate_headers from concurrent writes by the parallel
        # commit-detail workers.
        self._rate_lock = threading.Lock()

    def list_commits(self, repo: str, limit: int | None = None) -> Iterator[Commit]:
        """Yield commits for ``owner/name``, newest first.

        Phase 1 — collect SHAs: paginate the lightweight list endpoint (fast,
        one request per 100 commits).
        Phase 2 — fetch details in parallel: retrieve full commit diffs using a
        thread pool so N commits are in-flight simultaneously instead of one at
        a time. Cuts wall-clock time by ~8× compared to the sequential approach.

        ``limit`` caps the total commits yielded and is respected between phases.
        """
        shas = self._collect_shas(repo, limit=limit)
        yield from self._fetch_details_parallel(repo, shas)

    def _collect_shas(self, repo: str, limit: int | None) -> list[str]:
        """Return up to ``limit`` commit SHAs from the list endpoint, newest first."""
        url = f"{API_ROOT}/repos/{repo}/commits"
        params: dict | None = {"per_page": PER_PAGE}
        shas: list[str] = []
        page = 0
        log.info(f"Lendo repositório {repo}...")
        while url:
            page += 1
            response = self._get(url, params=params)
            params = None  # pagination URL already carries query params
            batch = response.json()
            log.info(f"Página {page} obtida ({len(batch)} commits)")
            for raw in batch:
                shas.append(raw["sha"])
                if limit is not None and len(shas) >= limit:
                    return shas
            url = _next_link(response.headers.get("Link"))
        return shas

    def _fetch_details_parallel(self, repo: str, shas: list[str]) -> Iterator[Commit]:
        """Fetch full commit details for all ``shas`` concurrently.

        Commits are yielded as each future completes (out of declaration order)
        because the detector sorts results by score at the end — commit order
        during processing does not matter.
        """
        total = len(shas)
        workers = min(PARALLEL_WORKERS, total) if total else 0
        if workers == 0:
            return
        log.info(f"Buscando detalhes de {total} commits ({workers} em paralelo)...")
        done = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(self.get_commit, repo, sha): sha for sha in shas}
            for future in as_completed(futures):
                yield future.result()
                done += 1
                if done % 25 == 0:
                    log.info(f"Progresso: {done}/{total} commits processados")

    def get_commit(self, repo: str, sha: str) -> Commit:
        """Fetch a single commit by SHA, including its per-file patches."""
        url = f"{API_ROOT}/repos/{repo}/commits/{sha}"
        data = self._get(url).json()
        return _to_commit(repo, data)

    # 500/502/503 are transient server errors worth retrying quickly.
    # 403/429 from GitHub's secondary rate limit need minutes, not seconds —
    # retrying fast just prolongs the ban. Surface them immediately.
    _RETRY_STATUSES = {500, 502, 503}
    _RETRY_DELAYS = (10, 30)  # seconds between retries

    def _get(self, url: str, params: dict | None = None) -> requests.Response:
        self._wait_for_rate_limit()
        for attempt, retry_delay in enumerate((*self._RETRY_DELAYS, None)):
            response = self._session.get(url, params=params, timeout=30)
            with self._rate_lock:
                self._last_rate_headers = {
                    "X-RateLimit-Remaining": response.headers.get("X-RateLimit-Remaining"),
                    "X-RateLimit-Reset": response.headers.get("X-RateLimit-Reset"),
                }
            if response.status_code not in self._RETRY_STATUSES:
                break
            if retry_delay is None:
                break  # exhausted retries — fall through to error raise
            log.warning(
                f"HTTP {response.status_code} em {url} — aguardando {retry_delay}s "
                f"(tentativa {attempt + 1}/{len(self._RETRY_DELAYS)})"
            )
            time.sleep(retry_delay)
        if response.status_code >= 400:
            raise GitHubError(f"GET {url} -> {response.status_code}: {response.text[:300]}")
        return response

    def _wait_for_rate_limit(self) -> None:
        with self._rate_lock:
            last = getattr(self, "_last_rate_headers", None)
            if not last or not last.get("X-RateLimit-Remaining"):
                return
            remaining = int(last["X-RateLimit-Remaining"])
            if remaining > RATE_LIMIT_PAUSE_THRESHOLD:
                return
            reset = int(last.get("X-RateLimit-Reset") or "0")
            delay = max(0, reset - int(time.time())) + 1
        # sleep OUTSIDE lock — other threads don't block on the same wait
        time.sleep(delay)


def _next_link(link_header: str | None) -> str | None:
    if not link_header:
        return None
    for part in link_header.split(","):
        section = part.strip()
        if section.endswith('rel="next"'):
            url = section[: section.index(";")].strip()
            return url[1:-1] if url.startswith("<") and url.endswith(">") else url
    return None


def _to_commit(repo: str, data: dict) -> Commit:
    sha = data["sha"]
    commit_meta = data["commit"]
    message: str = commit_meta["message"]
    author = (commit_meta.get("author") or {}).get("name") or "unknown"
    date_str = (commit_meta.get("author") or {}).get("date") or "1970-01-01T00:00:00Z"
    date = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
    # Only materialise files whose extension is in ANALYZED_EXTENSIONS. The
    # detector targets Java; non-Java files (Python, YAML, Markdown, etc.) are
    # silently discarded here so they never reach downstream feature
    # extraction, scoring, or the diff-size penalty.
    raw_files = [f for f in (data.get("files") or []) if f.get("patch")]
    relevant = [f for f in raw_files if _is_analyzed(f.get("filename", ""))]
    files = tuple(_to_file_diff(f) for f in relevant)
    skipped = len(raw_files) - len(relevant)
    if skipped:
        log.debug(
            f"commit {sha[:10]}: {skipped} arquivo(s) ignorado(s) "
            f"(extensão não analisada)"
        )
    url = data.get("html_url") or f"https://github.com/{repo}/commit/{sha}"
    return Commit(sha=sha, message=message, author=author, date=date, files=files, url=url)


def _is_analyzed(filename: str) -> bool:
    return any(filename.endswith(ext) for ext in config.ANALYZED_EXTENSIONS)


def _to_file_diff(raw: dict) -> FileDiff:
    return parse_file_patch(raw["patch"], raw["filename"], status=raw.get("status", "modified"))
