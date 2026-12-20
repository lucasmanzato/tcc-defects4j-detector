"""Gera a Figura 'Linha do tempo das versões do sistema' (linha_do_tempo.png/.pdf).

Datas conferidas no log de sessões do Claude Code (25/04 a 16/06/2026) e no Git.
A v0.1.0 foi desenvolvida de 25/04 a 26/05; o repositório Git só foi criado em
26/05, por isso o intervalo em vez de uma data única.

Uso: python scripts/build_timeline_figure.py [pasta_saida]
"""
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.path import Path as MPath
from matplotlib.patches import PathPatch

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("overleaf_final/figs")
OUT.mkdir(parents=True, exist_ok=True)

plt.rcParams.update({"font.family": "serif", "font.serif": ["DejaVu Serif"],
                     "pdf.fonttype": 42, "mathtext.fontset": "dejavuserif"})

# (rótulo, descrição, acima?)
VERSIONS = [
    ("v0.1.0 (25/04–26/05)", "Detector estrutural de\n$\\it{missNullCheck}$", True),
    ("v0.2.0 (26/05)", "Primeiros filtros de\nfalso positivo", False),
    ("v0.3.0 (09/06)", "Arquitetura multipadrão\ne condBlockRetAdd", True),
    ("v0.3.1 (09/06)", "Três filtros para\ncondBlockRetAdd", False),
    ("v0.3.2 (15/06)", "Refino do filtro de\nparâmetro defensivo", True),
    ("v0.4.0 (28/06)", "Coleta paralela, novos\nsinais e LLM local", False),
]
# (índice inicial, índice final, rótulo)
PHASES = [(0, 1, "Fase 1: um padrão"),
          (2, 4, "Fase 2: multipadrão e filtros"),
          (5, 5, "Fase 3: desempenho\ne IA local")]

XS = [1.0 + 2.0 * i for i in range(len(VERSIONS))]
FS_TITLE, FS_DESC, FS_PHASE = 13, 12.5, 11


def brace(ax, x0, x1, y, h=0.18):
    """Chave horizontal apontando para baixo, de x0 a x1 na altura y."""
    xm, q = (x0 + x1) / 2, min(0.35, (x1 - x0) / 4)
    verts = [(x0, y), (x0, y - h / 2), (x0 + q, y - h / 2), (xm - q, y - h / 2),
             (xm, y - h / 2), (xm, y - h),
             (xm, y - h / 2), (xm + q, y - h / 2), (x1 - q, y - h / 2),
             (x1, y - h / 2), (x1, y)]
    codes = [MPath.MOVETO, MPath.CURVE3, MPath.CURVE3, MPath.LINETO,
             MPath.CURVE3, MPath.CURVE3,
             MPath.MOVETO, MPath.CURVE3, MPath.LINETO,
             MPath.CURVE3, MPath.CURVE3]
    ax.add_patch(PathPatch(MPath(verts, codes), fill=False, lw=1.3, color="black"))


fig, ax = plt.subplots(figsize=(13, 4.2))
ax.set_xlim(-0.2, XS[-1] + 1.6)
ax.set_ylim(-2.6, 1.6)
ax.axis("off")

ax.annotate("", xy=(XS[-1] + 1.5, 0), xytext=(0, 0),
            arrowprops=dict(arrowstyle="-|>,head_length=1.0,head_width=0.45",
                            lw=2.5, color="black", shrinkA=0, shrinkB=0))

for x, (title, desc, above) in zip(XS, VERSIONS):
    ax.plot(x, 0, "o", ms=11, color="black", zorder=3)
    if above:
        ax.text(x, 1.15, title, ha="center", va="center", fontsize=FS_TITLE, weight="bold")
        ax.text(x, 0.65, desc, ha="center", va="center", fontsize=FS_DESC, linespacing=1.4)
    else:
        ax.text(x, -0.55, title, ha="center", va="center", fontsize=FS_TITLE, weight="bold")
        ax.text(x, -1.05, desc, ha="center", va="center", fontsize=FS_DESC, linespacing=1.4)

for i0, i1, label in PHASES:
    x0, x1 = XS[i0] - 0.6, XS[i1] + 0.6
    brace(ax, x0, x1, -1.65)
    ax.text((x0 + x1) / 2, -2.0, label, ha="center", va="top",
            fontsize=FS_PHASE, style="italic")

for ext in ("png",):
    fig.savefig(OUT / f"linha_do_tempo.{ext}", bbox_inches="tight", dpi=200)
print("ok:", OUT / "linha_do_tempo.png")
