"""Charts of reports/hw3.md and README.md (homework 3), drawn from the result files in git; no model calls.

    make report-charts-hw3      # -> reports/hw3/versions.png, orchestrator.png

  versions.png       the main agent: tasks passed on dev by version, and on test (blind v5g, final v6)
                     (evals/agent/results/<run>/{dev,test}.json)
  orchestrator.png   the orchestrator v1-v3 and the main agent on the same 16 tasks of dev and test: tasks passed and
                     $ per task (evals/agent/results/multi_v*/ and the saved traces of the main agent)
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "reports" / "hw3"
RESULTS = ROOT / "evals" / "agent" / "results"
# the same palette as reports/charts_hw2.py: the first slots of the categorical palette of the dataviz reference
BLUE, ORANGE = "#2a78d6", "#eb6834"
INK, INK_2, GRID, SURFACE = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"

VERSIONS = [  # (run, label on the axis)
    ("first_run", "v1"), ("v2", "v2"), ("v3", "v3"), ("v4", "v4"), ("v5", "v5"),
    ("v5g", "v5 + checks\nby code (v5g)"), ("v6", "final\n(v6)")]


def style():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
        "axes.edgecolor": GRID, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
        "axes.spines.top": False, "axes.spines.right": False, "axes.spines.left": False,
        "text.color": INK, "axes.labelcolor": INK_2, "xtick.color": INK_2, "ytick.color": INK_2,
        "axes.titleweight": "bold", "axes.titlesize": 12, "axes.titlelocation": "left",
        "font.size": 10, "legend.frameon": False})
    return plt


def save(fig, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name, dpi=150, bbox_inches="tight")
    print(f"  reports/hw3/{name}")


def metric(run: str, split: str, key: str = "pass"):
    path = RESULTS / run / f"{split}.json"
    return json.loads(path.read_text(encoding="utf-8"))["metrics"][key] if path.exists() else None


def draw_versions(dev: list[tuple[str, float]], test: dict[str, float]):
    """dev: (label, pass) in the order of the versions; test: {label: pass} for the versions measured on test."""
    plt = style()
    fig, ax = plt.subplots(figsize=(8.6, 4.2))
    x = list(range(len(dev)))
    ax.plot(x, [p for _, p in dev], color=BLUE, linewidth=2, marker="o", markersize=8,
            markeredgecolor=SURFACE, markeredgewidth=2, zorder=3, label="dev (47 tasks × 3 runs; v1: 1 run)")
    for i, (_, p) in enumerate(dev):
        ax.annotate(f"{p:.3f}", (i, p), textcoords="offset points", xytext=(0, 10), ha="center", fontsize=9, color=INK)
    labels = [lbl for lbl, _ in dev]
    tx = [labels.index(lbl) for lbl in test]
    ax.scatter(tx, list(test.values()), s=90, facecolor=SURFACE, edgecolor=ORANGE, linewidth=2.2, zorder=4,
               label="test (47 tasks × 3 runs)")
    for lbl, p in test.items():
        note = "blind: the first run on test" if "v5g" in lbl else "after the fixes, not blind"
        ax.annotate(f"{p:.3f}  {note}", (labels.index(lbl), p), textcoords="offset points", xytext=(0, -17),
                    ha="center", fontsize=9, color=INK)
    ax.set_xticks(x, labels)
    ax.set_ylim(0.6, 1.04)
    ax.set_yticks([0.6, 0.7, 0.8, 0.9, 1.0])
    ax.set_xlim(-0.4, len(dev) - 0.4)
    ax.set_ylabel("tasks passed")
    ax.grid(axis="x", visible=False)
    ax.set_title("The main agent: the share of tasks passed, by version")
    ax.legend(loc="upper left", ncol=2, bbox_to_anchor=(0, -0.22), handletextpad=0.4, columnspacing=1.6)
    return fig


def draw_orchestrator(rows: list[tuple[str, str, str, float, float]]):
    """rows: (split, who, label, pass, $ per task), top to bottom; who is "main" or "orchestrator"."""
    plt = style()
    fig, ax = plt.subplots(figsize=(8.6, 4.6))
    y, ticks, labels, last = 0, [], [], None
    for split, who, label, p, usd in rows:
        if last is not None and split != last:
            y += 0.8                                  # a gap between dev and test
        color = BLUE if who == "main" else ORANGE
        ax.plot([0.6, p], [y, y], color=GRID, linewidth=1, zorder=1)
        ax.scatter([p], [y], s=90, color=color, edgecolor=SURFACE, linewidth=2, zorder=3)
        ax.annotate(f"{p:.3f}", (p, y), textcoords="offset points", xytext=(9, -3.5), fontsize=9, color=INK)
        ax.annotate(f"${usd:.4f}", (1.075, y), textcoords="offset points", xytext=(0, -3.5), fontsize=9,
                    color=INK_2, annotation_clip=False)
        ticks.append(y)
        labels.append(f"{split}  ·  {label}")
        y, last = y + 1, split
    ax.set_yticks(ticks, labels)
    ax.invert_yaxis()
    ax.set_xlim(0.6, 1.06)
    ax.set_xticks([0.6, 0.7, 0.8, 0.9, 1.0])
    ax.set_xlabel("tasks passed (16 tasks × 3 runs)")
    ax.grid(axis="y", visible=False)
    ax.annotate("$ per task", (1.075, -0.75), fontsize=9, color=INK_2, fontweight="bold", annotation_clip=False)
    ax.set_title("The orchestrator and the main agent on the same 16 tasks")
    from matplotlib.lines import Line2D
    ax.legend(handles=[Line2D([], [], marker="o", linestyle="", markersize=9, color=BLUE, label="main agent"),
                       Line2D([], [], marker="o", linestyle="", markersize=9, color=ORANGE, label="orchestrator")],
              loc="upper left", ncol=2, bbox_to_anchor=(0, -0.13))
    return fig


def orchestrator_rows() -> list[tuple[str, str, str, float, float]]:
    """The rows of the orchestrator chart from the result files: the orchestrator from its summaries, the main agent
    on the same tasks from its saved traces (as multi.compare does)."""
    from agro.agent.evals import aggregate
    from agro.agent.multi import KINDS, _rows_of
    from agro.agent.tasks import load

    rows = []
    for split, main_runs, multi_runs in (("dev", [("v6", "main agent v6")],
                                          [("multi_v1", "orchestrator v1"), ("multi_v2", "orchestrator v2"),
                                           ("multi_v3", "orchestrator v3")]),
                                         ("test", [("v5g", "main agent v5g (blind)"), ("v6", "main agent v6 (not blind)")],
                                          [("multi_v3", "orchestrator v3 (blind)")])):
        tasks = [t for t in load(split) if t.kind in KINDS]
        for run, label in main_runs:
            m = aggregate(_rows_of(RESULTS / run, split, {t.id for t in tasks}), tasks)
            rows.append((split, "main", label, m["pass"], m["usd_per_task"]))
        for run, label in multi_runs:
            rows.append((split, "orchestrator", label, metric(run, split), metric(run, split, "usd_per_task")))
    return rows


def main() -> None:
    dev = [(lbl, metric(run, "dev")) for run, lbl in VERSIONS]
    test = {lbl: metric(run, "test") for run, lbl in VERSIONS if metric(run, "test") is not None}
    save(draw_versions(dev, test), "versions.png")
    save(draw_orchestrator(orchestrator_rows()), "orchestrator.png")


if __name__ == "__main__":
    main()
