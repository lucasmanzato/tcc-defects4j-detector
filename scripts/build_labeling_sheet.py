"""Build the manual-labeling sheet for the thesis from detector JSON outputs.

Reads every ``results/<repo>__<pattern>.json`` and writes one CSV row per
(repo, pattern, sha) candidate, with empty ``rotulo`` and ``justificativa``
columns to be filled by hand. Re-running keeps labels already filled in, so
the sheet can be regenerated safely.

Labels (``rotulo``):
    VP-padrao  -- fixes a bug AND the fix is the detected pattern
    VP-outro   -- fixes a bug, but not by adding the detected pattern
    FP         -- not a bug fix (feature, refactor, migration, test, style...)
    INC        -- inconclusive without the full project history
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

FIELDS = [
    "repo", "padrao", "sha", "score", "confianca", "forma", "ocorrencias",
    "linhas_diff", "mensagem", "url", "rotulo", "justificativa",
]
VALID_LABELS = {"", "VP-padrao", "VP-outro", "FP", "INC"}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--results-dir", type=Path, default=Path("results"))
    p.add_argument("--output", type=Path, default=Path("results/rotulacao.csv"))
    return p.parse_args()


def construct_of(evidence: dict) -> str:
    return evidence.get("null_check_construct") or evidence.get("cond_return_form") or ""


def load_existing(path: Path) -> dict[tuple[str, str, str], dict]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return {(r["repo"], r["padrao"], r["sha"]): r for r in csv.DictReader(fh, delimiter=";")}


def main() -> None:
    args = parse_args()
    existing = load_existing(args.output)
    rows: list[dict] = []
    for path in sorted(args.results_dir.glob("*__*.json")):
        run = json.loads(path.read_text(encoding="utf-8"))
        for cand in run["candidates"]:
            ev = cand["evidence"]
            key = (run["repo"], run["pattern"], cand["sha"][:10])
            old = existing.get(key, {})
            rows.append({
                "repo": run["repo"],
                "padrao": run["pattern"],
                "sha": cand["sha"][:10],
                "score": f"{cand['score']:.2f}",
                "confianca": cand["confidence"],
                "forma": construct_of(ev),
                "ocorrencias": cand["occurrences"],
                "linhas_diff": ev.get("diff_size_lines", ""),
                "mensagem": cand["message"].split("\n", 1)[0],
                "url": cand["url"],
                "rotulo": old.get("rotulo", ""),
                "justificativa": old.get("justificativa", ""),
            })
    bad = [r for r in rows if r["rotulo"] not in VALID_LABELS]
    if bad:
        raise SystemExit(f"Rótulos inválidos: {[(r['sha'], r['rotulo']) for r in bad]}")
    # utf-8-sig so Excel opens accents correctly
    with args.output.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)
    labeled = sum(1 for r in rows if r["rotulo"])
    print(f"{len(rows)} candidatos -> {args.output} ({labeled} já rotulados)")


if __name__ == "__main__":
    main()
