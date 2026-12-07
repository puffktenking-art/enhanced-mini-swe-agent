"""Build the poster figure from saved development results and the rollback replay."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

COLORS = {"Solved": ("#C4E8D6", "#174832"), "Visible only": ("#FBE6B6", "#67450B"),
          "Tests fail": ("#F5D6C9", "#783822"), "Rejected": ("#E9E9EE", "#45465A"),
          "Pass": ("#C4E8D6", "#174832"), "Fail": ("#F5D6C9", "#783822"), "Skipped": ("#FFFFFF", "#45465A")}


def grid(ax, headers, labels, values):
    for col, header in enumerate(headers):
        ax.text(col, -.88, header, ha="center", va="center", size=10, weight="bold", color="#263443")
    for row, (label, cells) in enumerate(zip(labels, values)):
        ax.text(-.59, row, label, ha="right", va="center", size=10, color="#20303D")
        for col, word in enumerate(cells):
            fill, ink = COLORS[word]
            ax.add_patch(FancyBboxPatch((col - .46, row - .36), .92, .72, boxstyle="round,pad=0.014,rounding_size=0.065",
                                        facecolor=fill, linewidth=0))
            ax.text(col, row, word, ha="center", va="center", color=ink, fontsize=9.5)
    ax.set(xlim=(-2.1, len(headers) - .48), ylim=(max(7.55, len(labels) - .45), -1.6))
    ax.axis("off")


def main(development: Path, demo: Path, output: Path, recovery: Path | None = None):
    manifest = json.loads((development / "manifest.json").read_text(encoding="utf-8"))
    followup = {r["task"]: r for r in json.loads(recovery.read_text(encoding="utf-8"))["rows"]} if recovery else {}
    values = []
    for case in manifest["cases"]:
        scores = []
        for mode in manifest["modes"]:
            row = json.loads((development / case / mode / "result.json").read_text(encoding="utf-8"))
            scores.append("Solved" if row["resolved_dev"] else "Visible only" if row["next_round_effective"]
                          else "Tests fail" if row["applied"] else "Rejected")
        if followup:
            r = followup[case]
            scores.append("Skipped" if not r["eligible"] else "Solved" if r["resolved_dev"] else "Visible only" if all(v == "PASSED" for v in r["visible"].values())
                          else "Tests fail" if r["applied"] else "Rejected")
        values.append(scores)
    demo_data = json.loads(demo.read_text(encoding="utf-8"))["visible_tests"]
    steps = ["base", "P1", "P2", "restored_P1", "restored_P2"]
    transitions = [["Pass" if demo_data[s]["test_behavior.py::test_" + t] == "PASSED" else "Fail"
                    for t in ("empty", "missing", "values")] for s in steps]
    fig, (left, right) = plt.subplots(1, 2, figsize=(13.6, 5.8), gridspec_kw={"width_ratios": [1.4, 1]}, facecolor="white")
    fig.subplots_adjust(left=.045, right=.985, top=.80, bottom=.13, wspace=.075)
    fig.text(.045, .924, "Patch outcomes and rollback verification", fontsize=21, weight="bold", color="#142A3B")
    left.set_title("Matched first attempts and a separate retry" if followup else "One repair attempt per configuration",
                   loc="left", fontsize=13, weight="bold", pad=10)
    right.set_title("Restoring the empty-list candidate", loc="left", fontsize=13, weight="bold", pad=10)
    grid(left, ["Full C", "No plan", "Raw log"] + (["Retry (+1)"] if followup else []), manifest["cases"], values)
    if followup:
        left.plot([2.5, 2.5], [-1.22, 7.4], color="#547166", linewidth=1, linestyle=":")
    grid(right, ["Empty list", "None", "Other list"], ["Base", "P1", "P2", "Restore P1", "Restore P2"], transitions)
    fig.text(.045, .075, "Eight constructed tasks. Each primary arm gets one call. The separate retry adds one call after full C is rejected."
             if followup else "Eight constructed tasks. Each arm gets one call. Solved requires both visible and held-out checks.",
             size=10, color="#38495B")
    fig.text(.045, .035, "Solved = all visible and held-out checks pass. The rollback replay uses scripted responses, real Git snapshots and Python tests.",
             size=10, color="#38495B")
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=190, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("development", type=Path)
    parser.add_argument("demo", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--recovery", type=Path)
    args = parser.parse_args()
    main(args.development, args.demo, args.output, args.recovery)
