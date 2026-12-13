"""Make offline, shareable cost and accuracy tables from complete paired comparisons."""

import csv
import json
import math
from pathlib import Path

import typer
from jinja2 import Environment, StrictUndefined

LABELS = {
    "mini": "mini-SWE-agent",
    "B-Trace": "B 单独",
    "BC-Guard": "旧 B+C · 未接 A",
    "ABC-Guide": "完整体 · 旧 C",
    "ABC-Guide-Preview": "完整体 · 新 C",
}


def frontier(scores: dict, cost: str) -> list[str]:
    """Keep ties, dropping an arm only when another is at least as good on both measures and better on one."""
    points = {name: (row[cost], row["resolved"]) for name, row in scores.items()}
    return [
        arm
        for arm, (price, solved) in sorted(points.items(), key=lambda item: item[1])
        if not any(p <= price and n >= solved and (p < price or n > solved) for p, n in points.values())
    ]


def cohort(title: str, folder: Path) -> dict:
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    with (folder / "paired.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    keys = list(dict.fromkeys(row["id"] for row in rows))
    arms = list(dict.fromkeys(row["arm"] for row in rows))
    pairs = {(r["id"], r["arm"]): r for r in rows}
    if (
        not {"mini", "SWE-agent"} <= set(arms)
        or set(arms) != set(summary)
        or len(pairs) != len(rows)
        or len(rows) != len(keys) * len(arms)
        or not keys
    ):
        raise ValueError("Incomplete or duplicate comparison")
    matrix = {key: [int(pairs[key, arm]["resolved"]) for arm in arms] for key in keys}
    tokens = {}
    for index, arm in enumerate(arms):
        data = summary[arm]
        totals = {}
        for field in ("input_tokens", "cached_tokens", "output_tokens", "calls"):
            values = [int(pairs[k, arm][field]) for k in keys]
            totals[field] = sum(values)
            if min(values) < 0 or round(totals[field] / len(keys), 2) != data["mean_" + field]:
                raise ValueError(f"Inconsistent {field} for {arm}")
        if any(int(pairs[k, arm]["cached_tokens"]) > int(pairs[k, arm]["input_tokens"]) for k in keys):
            raise ValueError(f"Cached tokens exceed input for {arm}")
        tokens[arm] = totals | {"total": totals["input_tokens"] + totals["output_tokens"]}
        solved = sum(values[index] for values in matrix.values())
        costs = sum(float(pairs[k, arm]["charged_usd"]) for k in keys)
        uncached = sum(float(pairs[k, arm]["uncached_usd"]) for k in keys)
        if (
            data["n"] != len(keys)
            or data["resolved"] != solved
            or data["usd_per_solution"] != (round(costs / solved, 6) if solved else None)
            or any(values[index] not in {0, 1} for values in matrix.values())
            or not math.isclose(data["usd"], costs, abs_tol=1e-9)
            or not math.isclose(data["uncached_usd"], uncached, abs_tol=1e-9)
            or data["held_usd"] != 0
            or data["rate"] != data["resolved"] / len(keys)
            or costs <= 0
        ):
            raise ValueError(f"Inconsistent results for {arm}")
    return {
        "title": title,
        "count": len(keys),
        "arms": arms,
        "scores": summary,
        "tokens": tokens,
        "max_tokens": max(1, max(t["total"] for t in tokens.values())),
        "outcomes": matrix,
        "tradeoffs": {"本次计费": frontier(summary, "usd"), "不计缓存折扣": frontier(summary, "uncached_usd")},
        "peak": max(data["usd"] for data in summary.values()),
    }


def render(out: Path, reports: list[str]) -> None:
    """Provide a fresh destination HTML file and one or more section names followed by =report-directory."""
    datasets = []
    for value in reports:
        title, _, folder = value.partition("=")
        if not title or not folder:
            raise ValueError("Expected title=folder")
        datasets.append(cohort(title, Path(folder)))
    template = Path(__file__).with_name("b_dashboard.html.jinja")
    env = Environment(autoescape=True, undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
    page = env.from_string(template.read_text(encoding="utf-8")).render(datasets=datasets, labels=LABELS)
    out.parent.mkdir(exist_ok=True, parents=True)
    with out.open("x", encoding="utf-8") as stream:
        stream.write(page)


if __name__ == "__main__":
    typer.run(render)
