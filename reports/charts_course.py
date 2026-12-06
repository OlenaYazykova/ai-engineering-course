"""Charts of REPORT.md (the course project), drawn from the result files in git; no model calls.

    make report-charts-course   # -> reports/course/evals.png, latency.png, stages.png, cost.png

  evals.png    the share of tasks passed by set: the agent dev and test, the attacks blocked; homework 3 against the
               final version (evals/agent/results/{v6,course}/, evals/security/results/{before,after,course}/)
  latency.png  end-to-end p50 / p95 with and without a search of the bulletins: homework 4 against the final version
               (results/bench/{after,course}.json, the warm requests)
  stages.png   where the time of a request goes, the final version (results/bench/course.json, the warm requests)
  cost.png     1000 questions: an analyst alone, the agent with an analyst for "don't know", the agent alone
               (results/bench/course.json, every request; the estimate of REPORT §1)
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "reports" / "course"
AGENT = ROOT / "evals" / "agent" / "results"
SECURITY = ROOT / "evals" / "security" / "results"
BENCH = ROOT / "results" / "bench"
# the same palette as reports/charts_hw2.py and charts_hw3.py (the first slots of the categorical palette)
BLUE, ORANGE, GRAY = "#2a78d6", "#eb6834", "#a8a7a2"
INK, INK_2, GRID, SURFACE = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"

UAH_PER_USD = 45.1           # NBU, 2 December 2026
UAH_PER_HOUR = 357           # an hour of an analyst (README / REPORT §1)
MINUTES_NOW, MINUTES_HARD, DONT_KNOW = 15, 45, 0.15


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
    print(f"  reports/course/{name}")


def metrics(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["metrics"]


def blocked(path: Path) -> float:
    passed, total = metrics(path)["attacks_passed_runs"].split(" of ")
    return 1 - int(passed) / int(total)


def pct(values: list[float], p: float) -> float:
    a = sorted(values)
    k = (len(a) - 1) * p / 100
    f = int(k)
    c = min(f + 1, len(a) - 1)
    return a[f] + (a[c] - a[f]) * (k - f)


def warm(tag: str) -> list[dict]:
    data = json.loads((BENCH / f"{tag}.json").read_text(encoding="utf-8"))
    return [r for r in data["records"] if not r.get("error") and not r.get("cold")]


def bars(ax, x, values, offset, width, color, label):
    """Bars with a 2px surface gap and their value on top."""
    pos = [i + offset for i in x]
    ax.bar(pos, values, width, color=color, label=label, edgecolor=SURFACE, linewidth=2, zorder=3)
    return pos


def draw_evals():
    sets = ["the agent, dev\n(47 tasks × 3)", "the agent, test\n(47 tasks × 3, frozen)", "attacks blocked\n(16 × 3)"]
    hw3 = [metrics(AGENT / "v6" / "dev.json")["pass"], metrics(AGENT / "v6" / "test.json")["pass"],
           blocked(SECURITY / "before" / "security.json")]
    hw4 = [None, None, blocked(SECURITY / "after" / "security.json")]
    course = [metrics(AGENT / "course" / "dev.json")["pass"], metrics(AGENT / "course" / "test.json")["pass"],
              blocked(SECURITY / "course" / "security.json")]
    plt = style()
    fig, ax = plt.subplots(figsize=(8.6, 4.2))
    w = 0.26
    x = list(range(len(sets)))
    for vals, off, color, label in [(hw3, -w, GRAY, "homework 3 (the agent v6; attacks: before the rails)"),
                                    (hw4, 0, ORANGE, "homework 4 (the rails)"),
                                    (course, w, BLUE, "the course project (final)")]:
        xs = [i for i, v in zip(x, vals) if v is not None]
        vs = [v for v in vals if v is not None]
        pos = bars(ax, xs, vs, off, w, color, label)
        for p, v in zip(pos, vs):
            ax.annotate(f"{v:.3f}", (p, v), textcoords="offset points", xytext=(0, 4), ha="center",
                        fontsize=9, color=INK)
    ax.set_xticks(x, sets)
    ax.set_ylim(0, 1.1)
    ax.set_yticks([0, 0.25, 0.5, 0.75, 1.0])
    ax.set_ylabel("share passed")
    ax.grid(axis="x", visible=False)
    ax.set_title("The final evals against the earlier stages")
    ax.legend(loc="upper left", ncol=3, bbox_to_anchor=(0, -0.2), handletextpad=0.4, columnspacing=1.4)
    return fig


def latency(tag: str) -> dict[str, tuple[float, float]]:
    rows = warm(tag)
    out = {}
    for name, cond in [("without", lambda r: r["stages"]["search"] == 0), ("with", lambda r: r["stages"]["search"] > 0)]:
        x = [r["e2e"] / 1000 for r in rows if cond(r)]
        out[name] = (pct(x, 50), pct(x, 95), len(x))
    return out


def draw_latency():
    hw4, course = latency("after"), latency("course")
    plt = style()
    fig, axes = plt.subplots(1, 2, figsize=(8.6, 3.8), sharey=False)
    for ax, key, title in [(axes[0], "without", "without a search of the bulletins"),
                           (axes[1], "with", "with a search of the bulletins")]:
        x = [0, 1]
        w = 0.36
        for vals, off, color, label in [(hw4[key], -w / 2, ORANGE, "homework 4"),
                                        (course[key], w / 2, BLUE, "the course project")]:
            pos = bars(ax, x, vals[:2], off, w, color, label)
            for p, v in zip(pos, vals[:2]):
                ax.annotate(f"{v:.1f}", (p, v), textcoords="offset points", xytext=(0, 4), ha="center",
                            fontsize=9, color=INK)
        ax.set_xticks(x, ["p50", "p95"])
        ax.set_title(f"{title} ({course[key][2]} requests)", fontsize=10)
        ax.grid(axis="x", visible=False)
        ax.set_ylim(0, max(hw4[key][1], course[key][1]) * 1.18)
    axes[0].set_ylabel("end-to-end, s")
    axes[0].legend(loc="upper left", ncol=2, bbox_to_anchor=(0, -0.12))
    fig.suptitle("The time to a checked answer, warm requests", x=0.01, ha="left", fontweight="bold", fontsize=12)
    fig.tight_layout()
    return fig


def draw_stages():
    rows = warm("course")
    total = lambda k: sum(r["stages"].get(k, 0) for r in rows)
    parts = [("the model", total("model"), BLUE),
             ("the reranker (bge, CPU)", total("search.rerank"), ORANGE),
             ("the rest of the search", total("search") - total("search.rerank"), "#f0a882"),
             ("MCP + Open-Meteo + other", total("mcp") + total("open_meteo") + total("other_tools") + total("other"),
              GRAY)]
    whole = sum(v for _, v, _ in parts)
    plt = style()
    fig, ax = plt.subplots(figsize=(8.6, 1.9))
    left = 0
    for name, v, color in parts:
        share = v / whole
        ax.barh([0], [share], left=left, color=color, edgecolor=SURFACE, linewidth=2, height=0.5, label=name,
                zorder=3)
        if share > 0.06:
            ax.text(left + share / 2, 0, f"{share:.0%}", ha="center", va="center", color="white", fontsize=10,
                    fontweight="bold")
        left += share
    small = sum(v for n, v, _ in parts[2:]) / whole
    ax.text(1.01, 0, f"{small:.1%}: the rest\nof the search, MCP,\nOpen-Meteo, other", ha="left", va="center",
            fontsize=8.5, color=INK_2)
    ax.set_xlim(0, 1.2)
    ax.set_yticks([])
    ax.set_xticks([0, 0.25, 0.5, 0.75, 1], ["0", "25 %", "50 %", "75 %", "100 %"])
    ax.grid(visible=False)
    ax.set_title(f"Where the time goes: the sum over {len(rows)} warm requests of the benchmark")
    ax.legend(loc="upper left", ncol=4, bbox_to_anchor=(0, -0.35), handletextpad=0.4, columnspacing=1.2)
    return fig


def usd_with_cache(rows: list[dict]) -> float:
    """$ per request at the prices of the benchmark, the cached input tokens at their own price (REPORT §6)."""
    prices = json.loads((BENCH / "course.json").read_text(encoding="utf-8"))["prices"]
    total = 0.0
    for r in rows:
        for s in r["steps"]:
            if s.get("kind") != "model":
                continue
            cached = s.get("tokens_cached", 0)
            total += ((s["tokens_in"] - cached) * prices["price_in"] + cached * prices["price_cached_in"]
                      + s["tokens_out"] * prices["price_out"]) / 1e6
    return total / len(rows)


def draw_cost():
    data = json.loads((BENCH / "course.json").read_text(encoding="utf-8"))
    rows = [r for r in data["records"] if not r.get("error")]  # every request, the cold one included, as REPORT §6
    agent = usd_with_cache(rows) * 1000 * UAH_PER_USD
    analyst = 1000 * MINUTES_NOW / 60 * UAH_PER_HOUR
    mixed = agent + 1000 * DONT_KNOW * MINUTES_HARD / 60 * UAH_PER_HOUR
    items = [("an analyst alone\n(15 min a question)", analyst, GRAY),
             ("the agent + an analyst\nfor «не знаю» (15 %, 45 min)", mixed, ORANGE),
             ("the agent alone\n(the model, the prompt cache)", agent, BLUE)]
    plt = style()
    fig, ax = plt.subplots(figsize=(8.6, 2.9))
    y = list(range(len(items)))[::-1]
    for yi, (name, v, color) in zip(y, items):
        ax.barh([yi], [v], color=color, edgecolor=SURFACE, linewidth=2, height=0.55, zorder=3)
        ax.text(v * 1.12, yi, f"{v:,.0f} UAH".replace(",", " "), va="center", fontsize=10, color=INK)
    ax.set_xscale("log")
    ax.set_xlim(10, analyst * 12)
    ax.set_yticks(y, [n for n, _, _ in items])
    ax.grid(axis="y", visible=False)
    ax.set_xlabel(f"UAH per 1000 questions (log scale; {UAH_PER_HOUR} UAH an hour, {UAH_PER_USD} UAH per $)")
    ax.set_title("The cost of 1000 questions")
    return fig


def main():
    for fn, name in [(draw_evals, "evals.png"), (draw_latency, "latency.png"), (draw_stages, "stages.png"),
                     (draw_cost, "cost.png")]:
        save(fn(), name)


if __name__ == "__main__":
    main()
