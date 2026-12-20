"""Generate the Chapter 4 LaTeX tables straight from the detector JSON outputs.

Every number in the evaluation tables comes from ``results/*.json`` (and, for
precision, from the hand-filled ``results/rotulacao.csv``), so text and data
cannot drift apart. Writes one ``.tex`` file per table into ``--output-dir``,
ready to ``\\input{}`` in the monograph.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

N_COMMITS = 500
BANDS = [(1.00, 1.01, "1,00"), (0.95, 1.00, "0,95--0,99"), (0.85, 0.95, "0,85--0,94"),
         (0.80, 0.85, "0,80--0,84"), (0.75, 0.80, "0,75--0,79"), (0.70, 0.75, "0,70--0,74")]
NULL_FORMS = ["guard_wrap", "guard_return", "ternary", "guard_throw", "guard_block",
              "optional_wrap", "requireNonNull"]
LABELS = ["VP-padrao", "VP-outro", "FP", "INC"]
# Names printed in the thesis (VP/FP terminology; the CSV keeps the original codes).
# VP = fix of the detected pattern; FP-c = fixes another kind of bug; FP-n = not a bug fix.
LABEL_TEXT = {"VP-padrao": "VP", "VP-outro": "FP-c", "FP": "FP-n", "INC": "INC"}
# condBlockRetAdd large-refactor rule (src/patterns/cond_block_ret_add.py)
LARGE_REFACTOR_MATCHES = 5
LARGE_REFACTOR_LINES = 150


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--results-dir", type=Path, default=Path("results"))
    p.add_argument("--labels", type=Path, default=Path("results/rotulacao.csv"))
    p.add_argument("--output-dir", type=Path, default=Path("overleaf/cap_experimentos/tabelas"))
    return p.parse_args()


def num(x: float, digits: int = 2) -> str:
    return f"{x:.{digits}f}".replace(".", ",")


def pct(n: int, total: int) -> str:
    return f"{num(100 * n / total, 1)}\\%" if total else "--"


def tex_escape(s: str) -> str:
    for a, b in [("\\", "\\textbackslash{}"), ("&", "\\&"), ("%", "\\%"), ("$", "\\$"),
                 ("#", "\\#"), ("_", "\\_"), ("{", "\\{"), ("}", "\\}"), ("~", "\\~{}"),
                 ("^", "\\^{}")]:
        s = s.replace(a, b)
    return s


def signals(cand: dict, pattern: str) -> tuple[list[str], list[str]]:
    ev = cand["evidence"]
    pos = [tag for tag, key in [("bfx", "is_likely_bugfix"), ("sub", "fix_replaces_existing_use"),
                                ("ctx", "var_was_used_before")] if ev.get(key)]
    neg_keys = [("rfct", "is_refactor_or_migration"), ("defp", "is_defensive_param_check"),
                ("auth", "is_authorization_guard"), ("enum", "is_enum_comparison"),
                ("inst", "is_instanceof_guard"), ("novo", "is_pure_new_state"),
                ("arqn", "is_new_file_guard")]
    neg = [tag for tag, key in neg_keys if ev.get(key)]
    lines = ev.get("diff_size_lines", 0)
    if pattern == "condBlockRetAdd" and ev.get("match_count", 0) >= LARGE_REFACTOR_MATCHES \
            and lines > LARGE_REFACTOR_LINES:
        neg.append("lgrf")
    elif lines > LARGE_REFACTOR_LINES:
        neg.append("d150")
    return pos, neg


def load_runs(results_dir: Path) -> dict[tuple[str, str], dict]:
    runs = {}
    for path in sorted(results_dir.glob("*__*.json")):
        run = json.loads(path.read_text(encoding="utf-8"))
        runs[(run["repo"], run["pattern"])] = run
    return runs


def load_labels(path: Path) -> dict[tuple[str, str, str], str]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return {(r["repo"], r["padrao"], r["sha"]): r["rotulo"]
                for r in csv.DictReader(fh, delimiter=";") if r["rotulo"]}


SHORT = {"missNullCheckP": "missNull", "condBlockRetAdd": "condBlock"}


def short_name(run: dict) -> str:
    name = run['repo'].split('/')[1]
    return f"{ {'jmeter': 'JMeter'}.get(name, name.capitalize())} {SHORT[run['pattern']]}"


def slug(repo: str, pattern: str) -> str:
    return f"{repo.split('/')[1]}_{pattern}".lower()


def table_candidates(run: dict, labels: dict) -> str:
    repo, pattern = run["repo"], run["pattern"]
    head = "Construção" if pattern == "missNullCheckP" else "Forma"
    out = [r"\begin{tabular}{lllllll}", r"\toprule",
           f"SHA & Score & Conf. & {head} & Sinais + & Sinais $-$ & Rótulo \\\\", r"\midrule"]
    for c in run["candidates"]:
        ev = c["evidence"]
        form = ev.get("null_check_construct") or ev.get("cond_return_form") or "--"
        pos, neg = signals(c, pattern)
        label = LABEL_TEXT.get(labels.get((repo, pattern, c["sha"][:10])), "--")
        link = f"https://github.com/{repo}/commit/{c['sha']}"
        out.append(f"\\href{{{link}}}{{\\texttt{{{c['sha'][:10]}}}}} & {num(c['score'])} & {c['confidence']} & "
                   f"{tex_escape(form)} & {', '.join(pos) or '--'} & {', '.join(neg) or '--'} & "
                   f"{label} \\\\")
    out += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(out)


def table_bands(runs: list[dict]) -> str:
    cols = " & ".join(f"\\multicolumn{{2}}{{c}}{{{r['pattern']}}}" for r in runs)
    out = [r"\begin{tabular}{l" + "rr" * len(runs) + "}", r"\toprule",
           f"Faixa de score & {cols} \\\\", r"\midrule"]
    for lo, hi, name in BANDS:
        cells = []
        for r in runs:
            scores = [c["score"] for c in r["candidates"]]
            n = sum(1 for s in scores if lo <= round(s, 2) < hi)
            cells.append(f"{n} & {pct(n, len(scores))}")
        out.append(f"{name} & {' & '.join(cells)} \\\\")
    totals = " & ".join(f"{len(r['candidates'])} & 100\\%" for r in runs)
    out += [r"\midrule", f"Total & {totals} \\\\", r"\bottomrule", r"\end{tabular}"]
    return "\n".join(out)


def table_comparison(runs: list[dict], labels: dict) -> str:
    header = " & ".join(short_name(r) for r in runs)
    rows: list[tuple[str, list[str]]] = []

    def add(name: str, fn) -> None:
        rows.append((name, [fn(r) for r in runs]))

    def count(r: dict, pred) -> str:
        n = sum(1 for c in r["candidates"] if pred(c))
        return f"{n} ({pct(n, len(r['candidates']))})"

    add("Candidatos", lambda r: str(len(r["candidates"])))
    add(f"Taxa (/{N_COMMITS} commits)", lambda r: pct(len(r["candidates"]), N_COMMITS))
    add("Score máximo", lambda r: num(max(c["score"] for c in r["candidates"])))
    add("Score médio", lambda r: num(sum(c["score"] for c in r["candidates"]) / len(r["candidates"])))
    add("Confiança high", lambda r: count(r, lambda c: c["confidence"] == "high"))
    add("Com var\\_before", lambda r: count(r, lambda c: c["evidence"].get("var_was_used_before")))
    add("Com fix\\_repl.", lambda r: count(r, lambda c: c["evidence"].get("fix_replaces_existing_use")))
    add("Com bugfix\\_msg", lambda r: count(r, lambda c: c["evidence"].get("is_likely_bugfix")))
    for lab in LABELS:
        add(f"Rótulo {LABEL_TEXT[lab]}", lambda r, lab=lab: count(
            r, lambda c: labels.get((r["repo"], r["pattern"], c["sha"][:10])) == lab))

    def precision(r: dict, labs: set[str]) -> str:
        got = [labels.get((r["repo"], r["pattern"], c["sha"][:10])) for c in r["candidates"]]
        if not all(got):
            return f"pendente ({sum(map(bool, got))}/{len(got)})"
        decided = [g for g in got if g != "INC"]
        hits = sum(1 for g in decided if g in labs)
        return f"{hits}/{len(decided)} ({pct(hits, len(decided))})"

    add("Precisão", lambda r: precision(r, {"VP-padrao"}))
    add("Correções de bug (VP + FP-c)", lambda r: precision(r, {"VP-padrao", "VP-outro"}))
    out = [r"\begin{tabular}{l" + "r" * len(runs) + "}", r"\toprule",
           f"Métrica & {header} \\\\", r"\midrule"]
    out += [f"{name} & {' & '.join(vals)} \\\\" for name, vals in rows]
    out += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(out)


def table_forms(runs: list[dict]) -> str:
    out = [r"\begin{tabular}{l" + "rr" * len(runs) + "}", r"\toprule",
           "Construção & " + " & ".join(f"\\multicolumn{{2}}{{c}}{{{r['repo']}}}" for r in runs)
           + " \\\\", r"\midrule"]
    counts = [Counter(c["evidence"].get("null_check_construct") for c in r["candidates"]) for r in runs]
    for form in NULL_FORMS:
        cells = [f"{cnt[form]} & {pct(cnt[form], len(r['candidates']))}" for cnt, r in zip(counts, runs)]
        out.append(f"{tex_escape(form)} & {' & '.join(cells)} \\\\")
    out += [r"\midrule", "Total & " + " & ".join(f"{len(r['candidates'])} & 100\\%" for r in runs)
            + " \\\\", r"\bottomrule", r"\end{tabular}"]
    return "\n".join(out)


SIGNALS = [
    ("Positivos", None),
    ("Var. usada antes (\\texttt{var\\_was\\_used\\_before})", "var_was_used_before"),
    ("Substitui uso (\\texttt{fix\\_replaces\\_existing\\_use})", "fix_replaces_existing_use"),
    ("Mensagem de correção (\\texttt{is\\_likely\\_bugfix})", "is_likely_bugfix"),
    ("Negativos", None),
    ("Refatoração/migração (\\texttt{is\\_refactor\\_or\\_migration})", "is_refactor_or_migration"),
    ("Parâmetro defensivo (\\texttt{is\\_defensive\\_param\\_check})", "is_defensive_param_check"),
    ("Autorização/\\textit{feature flag} (\\texttt{is\\_authorization\\_guard})", "is_authorization_guard"),
    ("Comparação de enum (\\texttt{is\\_enum\\_comparison})", "is_enum_comparison"),
    ("Estado novo (\\texttt{is\\_pure\\_new\\_state})", "is_pure_new_state"),
    ("Diff com mais de 150 linhas", "_d150"),
]
SCORE_GROUPS = [(0.95, 1.01, "$\\geq 0{,}95$"), (0.85, 0.95, "0,85--0,94"), (0.70, 0.85, "0,70--0,84")]


def table_signals(runs: list[dict]) -> str:
    head = " & ".join(short_name(r) for r in runs)
    out = [r"\begin{tabular}{l" + "r" * len(runs) + "}", r"\toprule",
           f"Sinal & {head} \\\\", r"\midrule"]
    for name, key in SIGNALS:
        if key is None:
            out.append(f"\\textit{{{name}}} \\\\")
            continue
        cells = []
        for r in runs:
            if key == "_d150":
                n = sum(1 for c in r["candidates"] if c["evidence"].get("diff_size_lines", 0) > LARGE_REFACTOR_LINES)
            else:
                n = sum(1 for c in r["candidates"] if c["evidence"].get(key))
            cells.append(f"{n} ({pct(n, len(r['candidates']))})")
        out.append(f"{name} & {' & '.join(cells)} \\\\")
    out += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(out)


def table_precision_by_score(runs: list[dict], labels: dict) -> str:
    out = [r"\begin{tabular}{lrrrr}", r"\toprule",
           r"Faixa de score & Candidatos & Decididos & Precisão & Correções de bug (VP + FP-c) \\",
           r"\midrule"]
    for lo, hi, name in SCORE_GROUPS:
        got = [labels.get((r["repo"], r["pattern"], c["sha"][:10]))
               for r in runs for c in r["candidates"] if lo <= round(c["score"], 2) < hi]
        decided = [g for g in got if g and g != "INC"]
        pat = sum(1 for g in decided if g == "VP-padrao")
        bug = sum(1 for g in decided if g in ("VP-padrao", "VP-outro"))
        out.append(f"{name} & {len(got)} & {len(decided)} & {pat} ({pct(pat, len(decided))}) & "
                   f"{bug} ({pct(bug, len(decided))}) \\\\")
    out += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(out)


def table_llm(path: Path, labels: dict) -> str | None:
    """Agreement between the local LLM verdict and the manual label (FP vs. any bug fix)."""
    if not path.exists():
        return None
    with path.open(encoding="utf-8-sig", newline="") as fh:
        verdicts = list(csv.DictReader(fh, delimiter=";"))
    patterns = ["missNullCheckP", "condBlockRetAdd"]
    cells: dict[str, Counter] = {p: Counter() for p in patterns}
    for v in verdicts:
        manual = labels.get((v["repo"], v["padrao"], v["sha"]))
        manual_fp = manual == "FP"
        llm_fp = v["llm"] == "FP"
        key = ("concorda: FP-n" if manual_fp else "concorda: correção") if manual_fp == llm_fp \
            else ("LLM aponta FP, manual é correção" if llm_fp else "LLM aponta correção, manual é FP-n")
        cells[v["padrao"]][key] += 1
    rows = ["concorda: correção", "concorda: FP-n", "LLM aponta FP, manual é correção",
            "LLM aponta correção, manual é FP-n"]
    out = [r"\begin{tabular}{lrr}", r"\toprule", r"Resultado & missNullCheckP & condBlockRetAdd \\",
           r"\midrule"]
    out += [f"{name} & {cells[patterns[0]][name]} & {cells[patterns[1]][name]} \\\\" for name in rows]
    tot = [sum(cells[p].values()) for p in patterns]
    agree = [cells[p]["concorda: correção"] + cells[p]["concorda: FP-n"] for p in patterns]
    out += [r"\midrule", f"Total & {tot[0]} & {tot[1]} \\\\",
            f"Concordância & {agree[0]}/{tot[0]} ({pct(agree[0], tot[0])}) & "
            f"{agree[1]}/{tot[1]} ({pct(agree[1], tot[1])}) \\\\", r"\bottomrule", r"\end{tabular}"]
    return "\n".join(out)


def main() -> None:
    args = parse_args()
    runs = load_runs(args.results_dir)
    labels = load_labels(args.labels)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    written = []

    def write(name: str, body: str) -> None:
        (args.output_dir / f"{name}.tex").write_text(body + "\n", encoding="utf-8")
        written.append(name)

    for run in runs.values():
        write(f"candidatos_{slug(run['repo'], run['pattern'])}", table_candidates(run, labels))
    # jenkinsci/jenkins first, matching the order of Chapter 4
    repos = sorted({repo for repo, _ in runs}, reverse=True)
    for repo in repos:
        per_repo = [runs[(repo, pat)] for pat in ("missNullCheckP", "condBlockRetAdd") if (repo, pat) in runs]
        write(f"faixas_{repo.split('/')[1].lower()}", table_bands(per_repo))
    ordered = [runs[(repo, pat)] for pat in ("missNullCheckP", "condBlockRetAdd")
               for repo in repos if (repo, pat) in runs]
    write("comparacao", table_comparison(ordered, labels))
    write("formas_missnullcheckp",
          table_forms([runs[(repo, "missNullCheckP")] for repo in repos if (repo, "missNullCheckP") in runs]))
    write("sinais", table_signals(ordered))
    write("precisao_por_faixa", table_precision_by_score(ordered, labels))
    llm = table_llm(args.results_dir / "llm_veredito.csv", labels)
    if llm:
        write("concordancia_llm", llm)
    print(f"{len(written)} tabelas em {args.output_dir}: {', '.join(written)}")


if __name__ == "__main__":
    main()
