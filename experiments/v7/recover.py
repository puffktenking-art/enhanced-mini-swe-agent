"""Second-stage correction on the two saved drafts only. Never repeat a generator."""

import json
import logging
import time

from experiments.v7.model import BudgetModel
from experiments.v7.pilot import AST, ROOT, SQL
from experiments.v7.revision import revise
from experiments.visible_pair import save

ANALYSIS = {
    SQL: (
        "The draft searched the top-level siblings for JOIN, but JOINs belong to nested FROM expressions. "
        "It suppressed real joins. Read the public example carefully: the single table alias is actually used "
        "to qualify a selected column. Existing tests also require L031 to flag unused aliases in single-table "
        "queries like select b from tbl as a and select * from tbl as a. Preserve those and the existing join "
        "logic. Consider the syntax tree and the scope of any exemption."
    ),
    AST: (
        "The draft allowed a DictUnpack marker itself to reach key.infer after a miss. The second attempt "
        "kept that marker out, but the outer value.infer generator can itself raise InferenceError before "
        "a mapping exists. The example checks for both a named dictionary and an unknown name. Preserve "
        "normal dictionary iteration, missing key handling, and the ability to find later entries."
    ),
}


def main():
    logging.disable(logging.CRITICAL)
    issues = {r["instance_id"]: r["problem_statement"] for r in json.loads((ROOT / "dev-public.json").read_text())}
    run = ROOT / "runs/v7/pair-03"
    run.mkdir()
    for case, analysis in ANALYSIS.items():
        source = ROOT / "runs/v7/pair-02" / case
        prior = json.loads((source / "usage.json").read_text())
        image = json.loads((source / "manifest.json").read_text())["image"]
        out = run / case
        out.mkdir()
        model = BudgetModel(ROOT, out, time.monotonic() + 120, {})
        model.call_limit = 1
        assert prior["calls"] < 30 and model.budget.spent() < 0.4
        try:
            report = revise(case, image, issues[case], source, out, model, analysis)
        except Exception as error:
            report = {"accepted": False, "error_type": type(error).__name__}
        report["additional_cost_usd"] = model.spent
        save(out, "result.json", report)
        print(case, report, flush=True)


if __name__ == "__main__":
    main()
