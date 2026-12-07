"""Prepare a reproducible human review of dev issues, reading only their public descriptions."""

import csv
import json
import re
from collections import defaultdict
from itertools import zip_longest
from pathlib import Path

import typer

from minisweagent.enhanced.issue import IssueContext, analyze, plan_reproduction

app = typer.Typer(add_completion=False)
FIELDS = ("actual", "expected", "constraints", "keywords", "unknowns")


def field_evidence(issue: IssueContext) -> dict[str, list[dict]]:
    lines = issue.raw_issue.splitlines()
    kinds = {
        "actual": {"actual"},
        "expected": {"expected", "expected_inferred", "expected_uncertain", "expected_proposal"},
        "constraints": {"constraint"},
        "unknowns": {"expected_uncertain", "expected_proposal"},
    }
    sources = {
        field: [
            {
                "kind": item.kind,
                "start_line": item.start_line,
                "end_line": item.end_line,
                "text": "\n".join(lines[item.start_line - 1 : item.end_line]),
            }
            for item in issue.evidence
            if item.kind in field_kinds
        ]
        for field, field_kinds in kinds.items()
    }
    sources["keywords"] = []
    for word in issue.keywords:
        pattern = re.compile(rf"(?<!\w){re.escape(word)}(?!\w)")
        for number, line in enumerate(lines, 1):
            if pattern.search(line):
                sources["keywords"].append({"value": word, "start_line": number, "end_line": number, "text": line})
                break
    return sources


@app.command()
def prepare(dataset: Path, out: Path, count: int = typer.Option(10, min=1)):
    import pyarrow.parquet as parquet

    rows = parquet.read_table(dataset, columns=["repo", "instance_id", "problem_statement"]).to_pylist()
    groups = defaultdict(list)
    for row in sorted(rows, key=lambda r: (r["repo"], r["instance_id"])):
        groups[row["repo"]].append(row)
    ordered = [r for batch in zip_longest(*groups.values()) for r in batch if r is not None]
    if count > len(ordered):
        raise typer.BadParameter(f"Dataset has only {len(ordered)} issues")
    out.mkdir(parents=True, exist_ok=False)
    with (out / "review.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["instance_id", *FIELDS, "reviewer", "notes"])
        writer.writeheader()
        for row in ordered[:count]:
            issue = analyze(row["problem_statement"])
            IssueContext.model_validate_json(issue.model_dump_json())
            record = {
                "instance_id": row["instance_id"],
                "issue": issue.model_dump(mode="json"),
                "reproduction": plan_reproduction(issue, row["repo"]).model_dump(mode="json"),
                "field_evidence": field_evidence(issue),
            }
            (out / (row["instance_id"] + ".json")).write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            writer.writerow({"instance_id": row["instance_id"]})
    typer.echo(f"{count} validated issue records. Human-review fields are blank.")


@app.command()
def score(review: Path):
    with review.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for field in FIELDS:
        marked = [r[field].strip() for r in rows if r[field].strip()]
        if any(x not in {"0", "1"} for x in marked):
            raise typer.BadParameter(f"Use 0, 1, or blank for {field}")
        n = sum(x == "1" for x in marked)
        typer.echo(f"{field}: {n}/{len(marked)}; pending {len(rows) - len(marked)}")


if __name__ == "__main__":
    app()
