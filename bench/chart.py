"""Before/after chart for the README (static PNG, rendered with matplotlib's Agg backend)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

# Reference categorical palette, fixed order: slot 1 = before, slot 2 = after.
BEFORE_COLOR = "#257de0"
AFTER_COLOR = "#f47230"
TEXT = "#191919"
TEXT_MUTED = "#666666"
GRID = "#e6e6e6"
METRICS = (("precision", "Precision"), ("recall", "Recall"), ("judge_success_rate", "Goals reached"))


def _by_key(results: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not results:
        return {}
    return {m["key"]: m["summary"] for m in results.get("modes", [])}


def render(after: dict[str, Any], before: dict[str, Any] | None, path: Path) -> Path:
    """Draw one panel per mode with grouped before/after bars for precision, recall and goals reached."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    now, then = _by_key(after), _by_key(before)
    keys = [k for k in ("offline", "llm") if k in now or k in then]
    fig, axes = plt.subplots(1, len(keys), figsize=(5.2 * len(keys), 3.8), squeeze=False, sharey=True)
    width = 0.36
    for ax, key in zip(axes[0], keys, strict=True):
        series = [("before", then.get(key), BEFORE_COLOR), ("after", now.get(key), AFTER_COLOR)]
        for offset, (label, summary, color) in zip((-width / 2, width / 2), series, strict=True):
            if summary is None:
                continue
            values = [float(summary.get(metric, 0.0)) for metric, _ in METRICS]
            xs = [i + offset for i in range(len(METRICS))]
            bars = ax.bar(xs, values, width=width - 0.04, color=color, label=label, zorder=2)
            for bar, value in zip(bars, values, strict=True):
                ax.annotate(
                    f"{value:.2f}",
                    (bar.get_x() + bar.get_width() / 2, value),
                    xytext=(0, 3),
                    textcoords="offset points",
                    ha="center",
                    fontsize=8,
                    color=TEXT,
                )
        title_mode = (now.get(key) or then.get(key) or {}).get("mode", key)
        times = " → ".join(f"{s['mean_seconds_per_task']:.2f}s" for s in (then.get(key), now.get(key)) if s)
        partial = then.get(key, {}).get("complete") is False
        note = f"  (before: {then[key]['tasks']} of {now.get(key, then[key])['tasks']} tasks)" if partial else ""
        ax.set_title(f"{title_mode}\nmean time per task: {times}{note}", fontsize=9.5, color=TEXT)
        ax.set_xticks(range(len(METRICS)), [name for _, name in METRICS], fontsize=9, color=TEXT)
        ax.set_ylim(0, 1.12)
        ax.yaxis.grid(True, color=GRID, zorder=0)
        ax.tick_params(axis="y", colors=TEXT_MUTED, labelsize=8)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(TEXT_MUTED)
    handles, labels = axes[0][0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, fontsize=9, loc="upper center", ncols=2, bbox_to_anchor=(0.5, 0.93))
    fig.suptitle("boheme-scout on the fixture tasks: before vs after", fontsize=11, color=TEXT)
    fig.tight_layout(rect=(0, 0, 1, 0.88))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150, facecolor="white")
    plt.close(fig)
    return path
