"""Mede o tempo real da coleta de commits (GitHubClient.list_commits).

Para cada valor de ``--workers``, ajusta ``github_client.PARALLEL_WORKERS`` em
tempo de execução (monkeypatch no módulo, sem editar o arquivo), consome todo o
``list_commits`` e mede o tempo com ``time.perf_counter``. Conta as requisições
feitas via ``GitHubClient._get`` e registra o ``X-RateLimit-Remaining`` antes e
depois de cada configuração.

Saídas:
- ``results/tempo_coleta.csv`` (repo, limit, workers, rodada, segundos,
  requisicoes, data_hora)
- ``results/tempo_coleta.md`` (resumo)

Erros 403/429 (rate limit secundário) interrompem a medição imediatamente;
nada é tentado de novo.
"""
from __future__ import annotations

import argparse
import csv
import logging
import os
import statistics
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _env import load_dotenv  # noqa: E402

load_dotenv()

from src import github_client  # noqa: E402
from src.github_client import API_ROOT, GitHubClient, GitHubError  # noqa: E402
from src.logger import setup_logging  # noqa: E402

RESULTS = ROOT / "results"
CSV_PATH = RESULTS / "tempo_coleta.csv"
MD_PATH = RESULTS / "tempo_coleta.md"
CSV_FIELDS = ["repo", "limit", "workers", "rodada", "segundos", "requisicoes", "data_hora"]


def rate_limit_remaining(client: GitHubClient) -> tuple[int, int, int]:
    """Consulta GET /rate_limit (não consome cota). Retorna (remaining, limit, reset)."""
    resp = client._session.get(f"{API_ROOT}/rate_limit", timeout=30)
    resp.raise_for_status()
    core = resp.json()["resources"]["core"]
    return int(core["remaining"]), int(core["limit"]), int(core["reset"])


class RequestCounter:
    """Envolve client._get (contagem lógica) e client._session.get (HTTP real)."""

    def __init__(self, client: GitHubClient) -> None:
        self._lock = threading.Lock()
        self.logical = 0
        self.http = 0
        orig_get = client._get  # bound method
        orig_http = client._session.get

        def counted_get(url, params=None):
            with self._lock:
                self.logical += 1
            return orig_get(url, params=params)

        def counted_http(*args, **kwargs):
            with self._lock:
                self.http += 1
            return orig_http(*args, **kwargs)

        client._get = counted_get  # type: ignore[method-assign]
        client._session.get = counted_http  # type: ignore[method-assign]

    def reset(self) -> None:
        with self._lock:
            self.logical = 0
            self.http = 0


def run_one(client: GitHubClient, counter: RequestCounter, repo: str, limit: int,
            workers: int) -> tuple[float, int, int, int]:
    github_client.PARALLEL_WORKERS = workers
    counter.reset()
    n = 0
    t0 = time.perf_counter()
    for _ in client.list_commits(repo, limit=limit):
        n += 1
    elapsed = time.perf_counter() - t0
    return elapsed, counter.logical, counter.http, n


def write_csv(rows: list[dict]) -> None:
    RESULTS.mkdir(exist_ok=True)
    with CSV_PATH.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in CSV_FIELDS})


def write_md(rows: list[dict], args, rl_start: int, rl_end: int | None, error: str | None) -> None:
    by_w: dict[int, list[dict]] = {}
    for r in rows:
        by_w.setdefault(r["workers"], []).append(r)
    lines = [
        "# Tempo de coleta de commits",
        "",
        f"- Repositório: `{args.repo}`",
        f"- Limite: {args.limit} commits",
        f"- Rodadas: {args.rounds}",
        f"- Gerado em: {datetime.now().isoformat(timespec='seconds')}",
        f"- X-RateLimit-Remaining no início: {rl_start}",
        f"- X-RateLimit-Remaining no fim: {rl_end if rl_end is not None else 'n/d'}",
        "",
        "| workers | rodadas | tempo médio (s) | tempo médio (min) | requisições | commits |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    means: dict[int, float] = {}
    for w in sorted(by_w):
        rs = by_w[w]
        mean = statistics.mean(r["segundos"] for r in rs)
        means[w] = mean
        reqs = "/".join(sorted({str(r["requisicoes"]) for r in rs}))
        commits = "/".join(sorted({str(r["commits"]) for r in rs}))
        lines.append(f"| {w} | {len(rs)} | {mean:.1f} | {mean / 60:.1f} | {reqs} | {commits} |")
    if 1 in means and len(means) > 1:
        lines.append("")
        for w in sorted(means):
            if w != 1:
                lines.append(f"- Ganho (1 / {w} workers): {means[1] / means[w]:.2f}×")
    lines += ["", "## Execuções", "",
              "| rodada | workers | segundos | requisições (_get) | HTTP reais | rate limit antes → depois |",
              "|---:|---:|---:|---:|---:|---|"]
    for r in rows:
        lines.append(f"| {r['rodada']} | {r['workers']} | {r['segundos']:.1f} | {r['requisicoes']} "
                     f"| {r['http']} | {r['rl_antes']} → {r['rl_depois']} |")
    if error:
        lines += ["", "## Interrompido", "", "```", error, "```"]
    MD_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default="jenkinsci/jenkins")
    ap.add_argument("--limit", type=int, default=500)
    ap.add_argument("--workers", default="1,4", help="lista separada por vírgula")
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--min-remaining", type=int, default=1100,
                    help="aborta se o rate limit disponível for menor que isto")
    args = ap.parse_args()
    workers_list = [int(x) for x in args.workers.split(",") if x.strip()]

    setup_logging(logging.WARNING)  # suprime progresso por página/commit
    client = GitHubClient(token=os.environ.get("GITHUB_TOKEN", ""))

    rl_start, rl_limit, rl_reset = rate_limit_remaining(client)
    reset_at = datetime.fromtimestamp(rl_reset).strftime("%H:%M:%S")
    print(f"Rate limit: {rl_start}/{rl_limit} disponíveis (reset às {reset_at})", flush=True)
    if rl_start < args.min_remaining:
        print(f"ABORTADO: menos de {args.min_remaining} requisições disponíveis.", flush=True)
        return 2

    counter = RequestCounter(client)
    rows: list[dict] = []
    error: str | None = None
    rl_end: int | None = None
    try:
        for rnd in range(1, args.rounds + 1):
            order = workers_list if rnd % 2 == 1 else list(reversed(workers_list))
            for w in order:
                rl_before = rate_limit_remaining(client)[0]
                print(f"[rodada {rnd}] workers={w} ...", flush=True)
                secs, logical, http, n = run_one(client, counter, args.repo, args.limit, w)
                rl_after = rate_limit_remaining(client)[0]
                print(f"[rodada {rnd}] workers={w}: {secs:.1f}s ({secs / 60:.1f} min), "
                      f"{logical} requisições (_get), {http} HTTP, {n} commits, "
                      f"rate limit {rl_before} -> {rl_after}", flush=True)
                rows.append({
                    "repo": args.repo, "limit": args.limit, "workers": w, "rodada": rnd,
                    "segundos": round(secs, 2), "requisicoes": logical,
                    "data_hora": datetime.now().isoformat(timespec="seconds"),
                    "http": http, "commits": n, "rl_antes": rl_before, "rl_depois": rl_after,
                })
                write_csv(rows)
    except GitHubError as exc:
        error = str(exc)
        print(f"ERRO GitHub (sem nova tentativa): {error}", flush=True)
    finally:
        try:
            rl_end = rate_limit_remaining(client)[0]
        except Exception:  # noqa: BLE001
            rl_end = None
        if rows:
            write_csv(rows)
        write_md(rows, args, rl_start, rl_end, error)
        print(f"Rate limit no fim: {rl_end}", flush=True)
        print(f"Salvo: {CSV_PATH} e {MD_PATH}", flush=True)
    return 1 if error else 0


if __name__ == "__main__":
    sys.exit(main())
