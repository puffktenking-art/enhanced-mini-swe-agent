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


def token_gaps(arms: list[str], keys: list[str], pairs: dict, summary: dict) -> list[dict]:
    """Decompose a paired token difference without treating an observed win as a causal effect."""
    comparisons = []
    for arm in arms:
        if arm in {"mini", "SWE-agent"}:
            continue
        refs = ["mini", "SWE-agent"]
        if arm == "ABC-Guide-Preview" and "ABC-Guide" in arms:
            refs.append("ABC-Guide")
        if arm.startswith("ABC-") and "BC-Guard" in arms:
            refs.append("BC-Guard")
        if (arm.startswith("ABC-") or arm == "BC-Guard") and "B-Trace" in arms:
            refs.append("B-Trace")
        for ref in refs:
            bins = {(1, 0): 0, (0, 1): 0, (1, 1): 0, (0, 0): 0}
            counts = bins.copy()
            for key in keys:
                left, right = pairs[key, arm], pairs[key, ref]
                result = int(left["resolved"]), int(right["resolved"])
                counts[result] += 1
                bins[result] += sum(int(left[field]) - int(right[field]) for field in ("input_tokens", "output_tokens"))
            audit = summary[arm]["against"][ref]
            if (counts[1, 0], counts[0, 1], counts[1, 1] + counts[0, 0]) != (
                audit["wins"],
                audit["losses"],
                audit["ties"],
            ):
                raise ValueError(f"Inconsistent paired outcomes for {arm} and {ref}")
            comparisons.append({"arm": arm, "ref": ref, "counts": counts, "gaps": bins, "total": sum(bins.values())})
    return comparisons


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
        "comparisons": token_gaps(arms, keys, pairs, summary),
        "usage": {pair: int(row["input_tokens"]) + int(row["output_tokens"]) for pair, row in pairs.items()},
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
