"""
Figures for the TKDE manuscript (paper/tkde/), generated only from committed
result files under benchmarks/results/, so every plotted value can be
regenerated and audited.

    pip install matplotlib numpy
    python3 paper/tkde/figures/make_figures.py     # from the repository root
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

plt.rcParams.update({
    "font.family": "serif", "font.size": 8.5, "axes.titlesize": 8.5,
    "axes.labelsize": 8.5, "xtick.labelsize": 7.5, "ytick.labelsize": 7.5,
    "legend.fontsize": 7, "pdf.fonttype": 42, "ps.fonttype": 42,
    "axes.spines.top": False, "axes.spines.right": False,
    "axes.linewidth": 0.6, "grid.color": "#dddddd", "grid.linewidth": 0.5,
})

ROOT = Path(__file__).resolve().parents[3]
RES = ROOT / "benchmarks" / "results"
RW = RES / "realworld"
OUT = Path(__file__).resolve().parent
MAIN, FIX, GATE = "7d09244", "1348380", "8ae7d10"
TM = "tokenmizer_v0.5.2"

SYSTEMS = [("sweagent_gpt4", "SA GPT-4"), ("sweagent_gpt4o", "SA GPT-4o"),
           ("sweagent_claude3opus", "SA C3 Opus"),
           ("sweagent_claude35sonnet", "SA C3.5 Sonnet"),
           ("openhands_codeact21", "OH C3.5 Sonnet")]
STYLE = {  # method -> (label, colour, marker)
    "tokenmizer": ("TokenMizer", "#1f4e79", "o"),
    "recent_window": ("Recent window", "#c55a11", "s"),
    "head_tail": ("Head + tail", "#7f7f7f", "^"),
    "mem0_style": ("Mem0-style", "#548235", "D"),
    "graphiti_style": ("Graphiti-style", "#7030a0", "v"),
}


def _load(p: Path) -> dict:
    return json.loads(p.read_text())


def _save(fig, name: str) -> None:
    for ext in ("pdf", "png"):
        fig.savefig(OUT / f"{name}.{ext}", dpi=300, bbox_inches="tight",
                    metadata={"CreationDate": None} if ext == "pdf" else None)
    plt.close(fig)


def fig_budget() -> None:
    d = _load(RW / f"budget_sweep_test_{MAIN}.json")
    budgets = d["budgets"]
    fig, axes = plt.subplots(1, 2, figsize=(7.0, 2.4), sharex=True)
    for ax, key, title in ((axes[0], "file_coverage", "Edited files in the resume"),
                           (axes[1], "runtime_error_coverage", "Runtime errors in the resume")):
        for m, (label, colour, marker) in STYLE.items():
            ys = [100 * d["summary"][m][str(b)][key]["value"] for b in budgets]
            lo = [100 * d["summary"][m][str(b)][key]["ci95"][0] for b in budgets]
            hi = [100 * d["summary"][m][str(b)][key]["ci95"][1] for b in budgets]
            ax.plot(budgets, ys, marker=marker, color=colour, label=label, lw=1.1, ms=3.5)
            ax.fill_between(budgets, lo, hi, color=colour, alpha=0.12, lw=0)
        ax.set_xscale("log", base=2)
        ax.set_xticks(budgets, [str(b) for b in budgets])
        ax.set_xlabel("Resume budget (tokens)")
        ax.set_ylabel("% of ground truth carried")
        ax.set_title(title)
        ax.grid(True, axis="y")
        ax.set_ylim(0, 80)
    axes[1].legend(loc="center right", bbox_to_anchor=(1.0, 0.55), frameon=False)
    _save(fig, "fig_budget")


def fig_cost_real() -> None:
    before = _load(RW / f"cost_replay_test_{MAIN}.json")
    after = _load(RW / f"cost_replay_test_{FIX}.json")
    fig, ax = plt.subplots(figsize=(3.45, 2.3))
    xs = range(len(SYSTEMS))
    w = 0.38
    for off, d, label, colour in ((-w / 2, before, f"main ({MAIN})", "#c55a11"),
                                  (w / 2, after, f"fixed ({FIX})", "#1f4e79")):
        vals = [100 * d["per_system"][s]["saving_vs_direct_cache"]["value"] for s, _ in SYSTEMS]
        ax.bar([x + off for x in xs], vals, w, color=colour, label=label)
    ax.axhline(0, color="#333333", lw=0.6)
    ax.set_xticks(list(xs), [lab for _, lab in SYSTEMS], rotation=25, ha="right")
    ax.set_ylabel("Saving vs self-caching client (%)")
    ax.legend(frameon=False, loc="lower right")
    ax.grid(True, axis="y")
    _save(fig, "fig_cost_real")


_ROW = re.compile(r"^\s*(\d+)\s+\d+\s+\|.*\|\s*(-?[\d.]+)%\s+(-?[\d.]+)%\s+\|")


def _savings(path: Path) -> tuple[list[int], list[float]]:
    xs, ys = [], []
    for line in path.read_text().splitlines():
        m = _ROW.match(line)
        if m:
            xs.append(int(m.group(1)))
            ys.append(float(m.group(3)))
    return xs, ys


def fig_chat_cost() -> None:
    fig, ax = plt.subplots(figsize=(3.45, 2.3))
    for commit, label, colour, marker in (
            (MAIN, "size-triggered instruction", "#c55a11", "s"),
            (GATE, "+ wait for windowing", "#7f7f7f", "^"),
            (FIX, "+ cache-aware cuts", "#1f4e79", "o")):
        xs, ys = _savings(RES / f"product_{commit}" / "savings.txt")
        ax.plot(xs, ys, marker=marker, color=colour, label=label, lw=1.0, ms=3)
    ax.axhline(0, color="#333333", lw=0.6)
    ax.set_xscale("log")
    ax.set_xlabel("Conversation length (turns)")
    ax.set_ylabel("Saving vs self-caching client (%)")
    ax.legend(frameon=False, loc="upper left")
    ax.grid(True, axis="y")
    _save(fig, "fig_chat_cost")


def fig_heldout() -> None:
    corpora = [("memorybench_n100_20261209", "Main\u2020"), ("heldout", "HO-1\u2020"),
               ("heldout2", "HO-2\u2020"), ("heldout3", "HO-3"), ("heldout4", "HO-4")]
    methods = [(TM, "TokenMizer", "#1f4e79"), ("mem0_style", "Mem0-style", "#548235"),
               ("graphiti_style", "Graphiti-style", "#7030a0"),
               ("sliding_window_10", "Sliding window", "#c55a11")]
    fig, ax = plt.subplots(figsize=(3.45, 2.3))
    w = 0.2
    for j, (m, label, colour) in enumerate(methods):
        vals, errs_lo, errs_hi = [], [], []
        for stem, _ in corpora:
            r = _load(RES / f"{stem}_{MAIN}.json")["results"][m]
            v = 100 * r["macro_f1"]
            vals.append(v)
            errs_lo.append(v - 100 * r["macro_f1_ci95"][0])
            errs_hi.append(100 * r["macro_f1_ci95"][1] - v)
        xs = [i + (j - 1.5) * w for i in range(len(corpora))]
        ax.bar(xs, vals, w, color=colour, label=label, yerr=[errs_lo, errs_hi],
               error_kw={"lw": 0.5, "capsize": 1})
    ax.set_xticks(range(len(corpora)), [lab for _, lab in corpora])
    ax.set_ylabel("Macro F1 (%)")
    ax.set_ylim(0, 100)
    ax.legend(frameon=False, ncol=4, loc="upper center", bbox_to_anchor=(0.5, 1.2),
              handlelength=1.0, columnspacing=0.8)
    ax.grid(True, axis="y")
    _save(fig, "fig_heldout")


def fig_real_methods() -> None:
    d = _load(RW / f"test_main_{MAIN}_all.json")["summary"]
    rows = [(TM, "TokenMizer"), ("graphiti_style", "Graphiti-style"),
            ("mem0_style", "Mem0-style"), ("graphrag_style", "GraphRAG-style"),
            ("memgpt_style", "MemGPT-style"), ("sliding_window_10", "Sliding window (10)"),
            ("naive_summary", "Naive summary"), ("naive_truncation", "Naive truncation")]
    fig, ax = plt.subplots(figsize=(3.45, 2.5))
    ys = range(len(rows))
    for off, key, label, colour in ((-0.2, "runtime_error_recall", "Runtime-error recall", "#1f4e79"),
                                    (0.2, "resume_runtime_error_coverage",
                                     "Runtime errors in resume", "#c55a11")):
        vals = [100 * d[m][key]["value"] for m, _ in rows]
        ax.barh([y + off for y in ys], vals, 0.38, color=colour, label=label)
    ax.set_yticks(list(ys), [lab for _, lab in rows])
    ax.invert_yaxis()
    ax.set_xlabel("% of runtime errors (716 test sessions)")
    ax.legend(frameon=False, loc="lower right")
    ax.grid(True, axis="x")
    _save(fig, "fig_real_methods")


def main() -> None:
    fig_budget()
    fig_chat_cost()
    fig_heldout()
    fig_real_methods()
    if (RW / f"cost_replay_test_{FIX}.json").exists():
        fig_cost_real()
    print("figures written to", OUT)


if __name__ == "__main__":
    main()
