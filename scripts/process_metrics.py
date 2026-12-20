"""Extract development-process metrics from a Claude Code session log (.jsonl).

Supports the Methodology chapter: counts the author's prompts, the agent's
tool calls, edits, test runs, rejections and interruptions, overall and per
version window (dates of the Git tags). Also writes every author prompt to a
CSV so interventions can be coded by hand (column ``categoria``).

The raw log contains secrets (GitHub token); keep it out of the repository and
publish only the outputs of this script after reviewing them.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path

# Version windows: (tag, last day included), from `git log --tags`.
VERSIONS = [
    ("v0.1.0", "2026-05-26"), ("v0.2.0", "2026-05-26"), ("v0.3.0", "2026-06-09"),
    ("v0.3.1", "2026-06-09"), ("v0.3.2", "2026-06-15"), ("v0.4.0", "2026-06-28"),
]
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
TEST_RUN = re.compile(r"\bpytest\b|unittest")
SECRET = re.compile(r"(ghp_|github_pat_)[A-Za-z0-9_]+")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("log", type=Path, nargs="+", help="session .jsonl file(s)")
    p.add_argument("--prompts-csv", type=Path, default=Path("results/prompts_autor.csv"))
    p.add_argument("--output", type=Path, default=Path("results/metricas_processo.md"))
    return p.parse_args()


def version_of(day: str) -> str:
    for tag, last in VERSIONS:
        if day <= last:
            return tag
    return "pos-v0.4.0"


def is_author_prompt(content) -> str | None:
    """Return the prompt text if this user entry was typed by the author."""
    if isinstance(content, str):
        text = content
    else:
        texts = [x.get("text", "") for x in content if x.get("type") == "text"]
        if not texts or any(x.get("type") == "tool_result" for x in content):
            return None
        text = "\n".join(texts)
    stripped = text.strip()
    if not stripped or stripped.startswith(("<task-notification", "<local-command",
                                            "Base directory for this skill",
                                            "[Request interrupted")):
        return None
    if "This session is being continued from a previous conversation" in stripped:
        return None
    return stripped


def main() -> None:
    args = parse_args()
    totals: Counter = Counter()
    per_version: dict[str, Counter] = {}
    tools: Counter = Counter()
    models: Counter = Counter()
    sessions: set[str] = set()
    days: set[str] = set()
    prompts: list[dict] = []

    for log in args.log:
        for raw in log.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            entry = json.loads(raw)
            ts = entry.get("timestamp")
            if not ts:
                continue
            day = ts[:10]
            ver = per_version.setdefault(version_of(day), Counter())
            msg = entry.get("message") or {}
            content = msg.get("content")
            if entry.get("sessionId"):
                sessions.add(entry["sessionId"])
            if entry.get("type") == "assistant":
                if msg.get("model") and msg["model"] != "<synthetic>":
                    models[msg["model"]] += 1
                for block in content or []:
                    if block.get("type") != "tool_use":
                        continue
                    name = block["name"]
                    tools[name] += 1
                    for c in (totals, ver):
                        c["chamadas de ferramenta"] += 1
                        if name in EDIT_TOOLS:
                            c["edições de arquivo"] += 1
                        if name in ("Bash", "PowerShell") and \
                                TEST_RUN.search(json.dumps(block.get("input", {}))):
                            c["execuções de testes"] += 1
            elif entry.get("type") == "user" and content:
                if isinstance(content, list):
                    for block in content:
                        if block.get("type") == "tool_result":
                            body = json.dumps(block.get("content"))
                            if "doesn't want to proceed" in body or "rejected" in body:
                                totals["ações rejeitadas pelo autor"] += 1
                                ver["ações rejeitadas pelo autor"] += 1
                        elif block.get("type") == "text" and "[Request interrupted" in block.get("text", ""):
                            totals["interrupções pelo autor"] += 1
                            ver["interrupções pelo autor"] += 1
                text = is_author_prompt(content)
                if text is not None:
                    days.add(day)
                    totals["prompts do autor"] += 1
                    ver["prompts do autor"] += 1
                    prompts.append({"data": ts[:16].replace("T", " "), "versao": version_of(day),
                                    "caracteres": len(text),
                                    "prompt": SECRET.sub("<TOKEN>", text.replace("\n", " ")),
                                    "categoria": ""})

    args.prompts_csv.parent.mkdir(parents=True, exist_ok=True)
    with args.prompts_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(prompts[0]), delimiter=";")
        writer.writeheader()
        writer.writerows(prompts)

    keys = ["prompts do autor", "chamadas de ferramenta", "edições de arquivo",
            "execuções de testes", "ações rejeitadas pelo autor", "interrupções pelo autor"]
    lines = ["# Métricas do processo de desenvolvimento", "",
             f"- Logs: {', '.join(p.name for p in args.log)}",
             f"- Sessões: {len(sessions)} | dias com prompts: {len(days)}",
             f"- Período: {min(days)} a {max(days)}",
             f"- Modelos: {', '.join(f'{m} ({n} respostas)' for m, n in models.most_common())}", "",
             "| Métrica | Total | " + " | ".join(per_version) + " |",
             "|---|---|" + "---|" * len(per_version)]
    for k in keys:
        lines.append(f"| {k} | {totals[k]} | " + " | ".join(str(v[k]) for v in per_version.values()) + " |")
    lines += ["", "## Ferramentas usadas pelo agente", "", "| Ferramenta | Chamadas |", "|---|---|"]
    lines += [f"| {n} | {c} |" for n, c in tools.most_common()]
    args.output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n{len(prompts)} prompts -> {args.prompts_csv}")


if __name__ == "__main__":
    main()
