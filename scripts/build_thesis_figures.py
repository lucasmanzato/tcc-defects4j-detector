"""Generate the thesis figures (PDF for LaTeX + PNG preview)."""
import sys
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
PREV = Path(sys.argv[2]); PREV.mkdir(parents=True, exist_ok=True)
BLUE, ORANGE = "#2a78d6", "#eb6834"
INK, INK2, GRID = "#0b0b0b", "#52514e", "#d9d8d4"
NL = "\n"
plt.rcParams.update({"font.family": "serif", "font.size": 9, "axes.edgecolor": INK2,
                     "axes.labelcolor": INK, "xtick.color": INK2, "ytick.color": INK2,
                     "pdf.fonttype": 42})


def save(fig, name):
    fig.savefig(OUT / f"{name}.pdf", bbox_inches="tight")
    fig.savefig(PREV / f"{name}.png", bbox_inches="tight", dpi=160)
    plt.close(fig)


def style(ax):
    ax.spines[["top", "right"]].set_visible(False)
    ax.yaxis.grid(True, color=GRID, lw=0.6); ax.set_axisbelow(True)


def label_bars(ax, bars):
    for b in bars:
        h = b.get_height()
        ax.text(b.get_x() + b.get_width() / 2, h + 0.3, f"{h:.0f}", ha="center", va="bottom",
                fontsize=7.5, color=INK2)


# ---------------------------------------------------------------- arquitetura
def arquitetura():
    fig, ax = plt.subplots(figsize=(6.3, 6.6))
    ax.set_xlim(0, 100); ax.set_ylim(0, 104); ax.axis("off")

    def box(x, y, w, h, lines, edge, bold=False, size=8.5, ha="center"):
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.3,rounding_size=1.2",
                                    lw=1.3, edgecolor=edge, facecolor="white"))
        tx = x + w / 2 if ha == "center" else x + 2
        ax.text(tx, y + h / 2, NL.join(lines), ha=ha, va="center", fontsize=size, color=INK,
                fontweight="bold" if bold else "normal", linespacing=1.3)

    def arrow(x1, y1, x2, y2, color=INK2, style="-|>"):
        ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                    arrowprops=dict(arrowstyle=style, color=color, lw=1.0, shrinkA=0, shrinkB=0))

    steps = [["1. Coleta"], ["2. Filtragem"], ["3. Reconhecimento", "estrutural"],
             ["4. Pontuação"], ["5. Corte por limiar"], ["6. Interpretação", "(opcional)"]]
    rh, gap, top = 9.5, 3.5, 92
    ys = [top - i * (rh + gap) for i in range(6)]
    sx, sw, mx, mw = 1, 27, 36, 63
    for i, (y, s) in enumerate(zip(ys, steps)):
        box(sx, y, sw, rh, s, ORANGE if i in (2, 3) else BLUE, bold=True)
        if i < 5:
            arrow(sx + sw / 2, y - 0.4, sx + sw / 2, ys[i + 1] + rh + 0.4)
        arrow(sx + sw + 0.6, y + rh / 2, mx - 0.6, y + rh / 2, color=GRID, style="-")
    mods = {0: ["src/github_client.py: baixa os commits pela API",
                "do GitHub e mantém apenas os arquivos .java"],
            1: ["src/diff_parser.py: separa as linhas do diff; o detector",
                "de cada padrão ignora os arquivos de teste"],
            4: ["src/detector.py: aplica os padrões numa só passagem",
                "(detect_multi), aplica o limiar e ordena o resultado"],
            5: ["scripts/analyze_with_ai.py: explica os candidatos",
                "com o llama3.2 executado localmente"]}
    for i, t in mods.items():
        box(mx, ys[i], mw, rh, t, BLUE, size=7.5, ha="left")
    y3 = ys[3]; h34 = ys[2] + rh - y3
    box(mx, y3, mw, h34,
        ["src/patterns/<padrão>.py: uma classe por padrão, que",
         "implementa a interface PatternDetector, com",
         "os métodos extract_evidence, find_matches,",
         "score e confidence_level. Contém a máscara",
         "estrutural, os sinais, os pesos e as penalidades."], ORANGE, size=7.5, ha="left")
    yb = 5.5
    box(1, yb + 8.5, 31, 7, ["src/models.py", "(Commit, FileDiff, ...)"], BLUE, size=7)
    box(34.5, yb + 8.5, 31, 7, ["src/patterns/__init__.py", "(registro PATTERNS)"], ORANGE, size=7)
    box(68, yb + 8.5, 31, 7, ["src/config.py", "(limiar, palavras-chave)"], BLUE, size=7)
    box(1, yb, 98, 5.5,
        ["Saída: results/<repositório>__<padrão>.json (candidatos, scores, evidências e trechos)"],
        BLUE, size=7.5)
    ax.add_patch(FancyBboxPatch((2, 0), 2, 2, boxstyle="round,pad=0.1", lw=1.3, edgecolor=BLUE,
                                facecolor="white"))
    ax.text(5.5, 1, "comum a todos os padrões (não muda)", va="center", fontsize=7.5, color=INK2)
    ax.add_patch(FancyBboxPatch((52, 0), 2, 2, boxstyle="round,pad=0.1", lw=1.3, edgecolor=ORANGE,
                                facecolor="white"))
    ax.text(55.5, 1, "criado ou alterado ao adicionar um padrão", va="center", fontsize=7.5,
            color=INK2)
    save(fig, "arquitetura")


# ---------------------------------------------------------------- faixas de score
BANDS = ["1,00", "0,95–0,99", "0,85–0,94", "0,80–0,84", "0,75–0,79", "0,70–0,74"]
FAIXAS = {"jenkinsci/jenkins": ([3, 4, 3, 4, 3, 1], [4, 1, 2, 1, 1, 2]),
          "apache/jmeter": ([0, 11, 0, 5, 4, 0], [0, 6, 1, 1, 1, 0])}


def faixas():
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.9), sharey=True)
    for ax, (repo, (null, cond)) in zip(axes, FAIXAS.items()):
        xs = range(len(BANDS)); bw = 0.38
        b1 = ax.bar([x - bw / 2 - 0.01 for x in xs], null, bw, color=BLUE, label="missNullCheckP")
        b2 = ax.bar([x + bw / 2 + 0.01 for x in xs], cond, bw, color=ORANGE, label="condBlockRetAdd")
        label_bars(ax, b1); label_bars(ax, b2)
        ax.set_xticks(list(xs)); ax.set_xticklabels(BANDS, rotation=30, ha="right", fontsize=7.5)
        ax.set_title(f"{repo} ({sum(null)} e {sum(cond)} candidatos)", fontsize=8.5, color=INK)
        ax.set_xlabel("Faixa de score"); style(ax)
    axes[0].set_ylabel("Candidatos"); axes[0].set_ylim(0, 13)
    axes[0].legend(frameon=False, fontsize=7.5, loc="upper right")
    save(fig, "faixas_score")


# ---------------------------------------------------------------- precisão por faixa
def precisao():
    groups = ["≥ 0,95" + NL + "(28 decididos)", "0,85–0,94" + NL + "(6 decididos)",
              "0,70–0,84" + NL + "(23 decididos)"]
    prec = [7.1, 50.0, 4.3]; bug = [53.6, 66.7, 30.4]
    hits_p = [2, 3, 1]; hits_b = [15, 4, 7]
    fig, ax = plt.subplots(figsize=(6.0, 2.9))
    xs = range(3); bw = 0.36
    b1 = ax.bar([x - bw / 2 - 0.01 for x in xs], prec, bw, color=BLUE, label="Precisão (VP)")
    b2 = ax.bar([x + bw / 2 + 0.01 for x in xs], bug, bw, color=ORANGE,
                label="Correções de bug (VP + FP-c)")
    for bars, hits in ((b1, hits_p), (b2, hits_b)):
        for b, n in zip(bars, hits):
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1.2,
                    f"{b.get_height():.0f}% ({n})", ha="center", va="bottom",
                    fontsize=7.5, color=INK2)
    ax.set_xticks(list(xs)); ax.set_xticklabels(groups, fontsize=8)
    ax.set_ylabel("% dos candidatos decididos"); ax.set_ylim(0, 80)
    ax.set_xlabel("Faixa de score"); style(ax)
    ax.legend(frameon=False, fontsize=7.5, loc="upper left")
    save(fig, "precisao_faixa")


# ---------------------------------------------------------------- tipos de commit
def tipos():
    cats = ["Dependência", "Manutenção", "Correção de bug", "Funcionalidade", "Refatoração",
            "Teste", "Documentação", "Sem classificação"]
    jen = [293, 68, 52, 30, 13, 5, 3, 15]; jm = [247, 93, 37, 12, 45, 24, 8, 12]
    tj, tm = sum(jen), sum(jm)
    fig, ax = plt.subplots(figsize=(6.4, 3.3))
    ys = list(range(len(cats)))[::-1]; bh = 0.38
    b1 = ax.barh([y + bh / 2 + 0.01 for y in ys], [100 * v / tj for v in jen], bh, color=BLUE,
                 label=f"jenkinsci/jenkins ({tj} commits)")
    b2 = ax.barh([y - bh / 2 - 0.01 for y in ys], [100 * v / tm for v in jm], bh, color=ORANGE,
                 label=f"apache/jmeter ({tm} commits)")
    for bars, vals in ((b1, jen), (b2, jm)):
        for b, v in zip(bars, vals):
            ax.text(b.get_width() + 0.6, b.get_y() + b.get_height() / 2,
                    f"{v} ({b.get_width():.0f}%)", va="center", fontsize=7, color=INK2)
    ax.set_yticks(ys); ax.set_yticklabels(cats, fontsize=8)
    ax.set_xlabel("% dos commits não apontados pelo detector"); ax.set_xlim(0, 75)
    ax.spines[["top", "right"]].set_visible(False)
    ax.xaxis.grid(True, color=GRID, lw=0.6); ax.set_axisbelow(True)
    ax.legend(frameon=False, fontsize=7.5, loc="lower right")
    save(fig, "tipos_commits")


arquitetura(); faixas(); precisao(); tipos()
print("ok")
