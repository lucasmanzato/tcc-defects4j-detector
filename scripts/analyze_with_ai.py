"""Interpreta os resultados do detector com Ollama (LLM local).

Para cada commit flagrado, a IA explica a correção realizada com base
nos dados estruturais do JSON (snippet, construct, evidências). Não
consulta o repositório nem tem contexto externo — trabalha somente
com o que o detector extraiu.

Uso:
    python scripts/analyze_with_ai.py                   # modelo padrão (llama3.2)
    python scripts/analyze_with_ai.py llama3.2          # modelo explícito
    python scripts/analyze_with_ai.py --file results/jenkinsci_jenkins__missnullcheckp.json
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import requests

ROOT = Path(__file__).resolve().parents[1]
OLLAMA_URL = "http://localhost:11434/api/chat"
DEFAULT_MODEL = "llama3.2"

# ---------------------------------------------------------------------------
# Glossário de constructs — enviado ao modelo para que ele entenda os tipos
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """\
Você é um pesquisador de engenharia de software. Receberá uma lista de commits Java \
identificados por um detector automático de padrões de correção de bug. Para cada commit \
você tem: a mensagem, o tipo de construção adicionada, trechos do código modificado e \
sinais de evidência calculados pelo detector.

Construções possíveis:
- guard_return / guard_throw / guard_block / guard_wrap: verificações de nulo adicionadas
- ternary: expressão ternária null-safe adicionada
- optional_wrap: uso de Optional ou Objects::nonNull adicionado
- return_expression / return_value: cláusula de retorno antecipado adicionada

Sinais de evidência — POSITIVOS (indicam correção genuína):
- mensagem_bugfix: a mensagem do commit sugere correção de bug ou segurança

Sinais de evidência — NEGATIVOS (sugerem falso positivo):
- refactor: commit é migração ou atualização de dependência
- auth_guard: o guard adicionado é de autorização ou feature-flag, não de bug
- enum_cmp: a condição compara constantes enum (não típico de correção de bug)
- defensive_param: guard em parâmetro de método novo (programação defensiva)
- new_state: bloco adiciona funcionalidade nova, não é guard defensivo
- diff_muito_grande: diff extenso sugere feature ou refactor, não correção pontual

Para cada commit, escreva UMA entrada com:
- Uma frase descrevendo o que o código adicionado faz (baseie-se no snippet)
- Uma frase explicando qual problema isso provavelmente corrige

Ao final, adicione uma seção "## Possíveis Falsos Positivos" listando os commits \
que têm sinais negativos predominantes, com uma linha de motivo cada.

Responda inteiramente em português brasileiro. Seja direto e específico — \
use o snippet de código para embasar cada explicação.
"""


# ---------------------------------------------------------------------------
# Formatação do prompt
# ---------------------------------------------------------------------------

def _signals(ev: dict) -> tuple[list[str], list[str]]:
    """Retorna (sinais_positivos, sinais_negativos)."""
    pos, neg = [], []
    if ev.get("is_likely_bugfix"):
        pos.append("mensagem_bugfix")
    if ev.get("is_refactor_or_migration"):
        neg.append("refactor")
    if ev.get("is_authorization_guard") or ev.get("is_instanceof_guard"):
        neg.append("auth_guard")
    if ev.get("is_enum_comparison"):
        neg.append("enum_cmp")
    if ev.get("is_defensive_param_check"):
        neg.append("defensive_param")
    if ev.get("is_pure_new_state"):
        neg.append("new_state")
    if ev.get("diff_size_lines", 0) > 150:
        neg.append("diff_muito_grande")
    return pos, neg


def _format_candidate(idx: int, total: int, c: dict, pattern: str) -> str:
    ev = c.get("evidence", {})
    pos, neg = _signals(ev)
    construct_key = "null_check_construct" if pattern == "missNullCheckP" else "cond_return_form"
    construct = ev.get(construct_key, "?")
    snippets = "  |  ".join(
        m["snippet"][:90] for m in c.get("matches", [])[:3]
    )
    sinais = []
    if pos:
        sinais.append(f"POSITIVOS: {', '.join(pos)}")
    if neg:
        sinais.append(f"NEGATIVOS: {', '.join(neg)}")

    return "\n".join([
        f"--- COMMIT {idx}/{total} ---",
        f"SHA: {c['sha'][:10]}",
        f"Mensagem: {c['message'][:100]}",
        f"Construção: {construct}",
        f"Sinais: {' | '.join(sinais) if sinais else 'nenhum'}",
        f"Código adicionado: {snippets or '(sem snippet)'}",
    ])


def build_prompt(result: dict) -> str:
    pattern = result["pattern"]
    candidates = result["candidates"]
    total = len(candidates)
    parts = [
        f"Padrão: {pattern} | {total} commits para analisar",
        "",
    ]
    for i, c in enumerate(candidates, 1):
        parts.append(_format_candidate(i, total, c, pattern))
        parts.append("")
    parts.append(
        "Agora escreva a análise seguindo o formato do sistema. "
        "Processe TODOS os commits acima antes de escrever a seção de falsos positivos."
    )
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Chamada ao Ollama
# ---------------------------------------------------------------------------

def call_ollama(prompt: str, model: str, label: str = "") -> str:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "stream": True,
        "options": {"temperature": 0.2, "num_predict": 3000},
    }
    tag = f" · {label}" if label else ""
    print(f"\n[Ollama · {model}{tag}] Gerando...\n")
    print("=" * 70)
    collected: list[str] = []
    with requests.post(OLLAMA_URL, json=payload, stream=True, timeout=600) as resp:
        if resp.status_code != 200:
            print(f"Erro Ollama {resp.status_code}: {resp.text[:300]}", file=sys.stderr)
            return ""
        for raw in resp.iter_lines():
            if not raw:
                continue
            chunk = json.loads(raw)
            token = chunk.get("message", {}).get("content", "")
            if token:
                print(token, end="", flush=True)
                collected.append(token)
            if chunk.get("done"):
                break
    print("\n" + "=" * 70)
    return "".join(collected)


# ---------------------------------------------------------------------------
# I/O
# ---------------------------------------------------------------------------

def load_results(paths: list[Path]) -> list[dict]:
    results = []
    for p in paths:
        if "ai_analysis" in p.name or "_report" in p.name:
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if "candidates" in data:
                results.append(data)
                print(f"Carregado: {p.name} ({len(data['candidates'])} candidatos)")
        except Exception as exc:
            print(f"Erro ao ler {p.name}: {exc}", file=sys.stderr)
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Interpreta resultados do detector com Ollama")
    parser.add_argument("model", nargs="?", default=DEFAULT_MODEL, help=f"Modelo Ollama (padrão: {DEFAULT_MODEL})")
    parser.add_argument("--file", "-f", action="append", dest="files", help="JSON específico (pode repetir)")
    args = parser.parse_args()

    paths = [Path(f) for f in args.files] if args.files else sorted((ROOT / "results").glob("*.json"))
    if not paths:
        print("Nenhum arquivo JSON encontrado em results/", file=sys.stderr)
        return 1

    results = load_results(paths)
    if not results:
        return 1

    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = ROOT / "results" / f"ai_analysis_{timestamp}.md"

    header = [
        f"# Interpretação dos Resultados — {args.model}",
        f"**Data:** {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}  ",
        f"**Modelo:** {args.model}  ",
        f"**Padrões:** {', '.join(r['pattern'] for r in results)}",
        "",
    ]
    sections: list[str] = header

    try:
        for result in results:
            prompt = build_prompt(result)
            est = len(prompt) // 4
            print(f"\nPrompt ({result['pattern']}): ~{est} tokens")
            text = call_ollama(prompt, model=args.model, label=result["pattern"])
            if text:
                sections.append(f"# Padrão: {result['pattern']}")
                sections.append("")
                sections.append(text.strip())
                sections.append("")
    except requests.ConnectionError:
        print("\nOllama não está em http://localhost:11434 — execute: ollama serve", file=sys.stderr)
        return 1

    report_path.write_text("\n".join(sections), encoding="utf-8")
    print(f"\nRelatório salvo em: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
