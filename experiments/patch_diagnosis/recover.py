"""Predeclared extra round on every rejected full-C development proposal."""

import hashlib
import json
import os
import subprocess
import tempfile
import urllib.request
from pathlib import Path

import typer

from minisweagent.enhanced.adapters import Budget
from minisweagent.enhanced.contracts import Diagnosis, IssueContext, TestResult
from minisweagent.enhanced.events import EventLog
from minisweagent.enhanced.patch.generator import PatchService
from minisweagent.enhanced.patch.recovery import repair_rejected
from minisweagent.exceptions import FormatError
from run import HERE, IMAGE, context, local_model, probe, save, seed, source


def main(frozen: Path, output: Path):
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    os.environ.setdefault("MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT", "1")
    original = json.loads((frozen / "manifest.json").read_text(encoding="utf-8"))
    if not (frozen / "summary.json").is_file():
        raise ValueError("Finish and freeze all 24 first-round decisions before running the follow-up")
    with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=5) as resp:
        local_digest = next(m["digest"] for m in json.load(resp)["models"] if m["name"] == "llama3:8b")
    image = subprocess.check_output(["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"], text=True).strip()
    if local_digest != original["model_digest"] or image != original["image_digest"]:
        raise ValueError("Recovery requires the original model and test image")
    output.mkdir(parents=True, exist_ok=True)
    manifest = {"first_round": hashlib.sha256((frozen / "manifest.json").read_bytes()).hexdigest(),
                "cases": original["cases"], "eligibility": "all full-C proposals with a recorded validation or format error",
                "target_policy": "highest-ranked retrieved definition", "additional_calls": 1, "max_total_calls": 2,
                "model_digest": local_digest, "image_digest": image, "seed": 7, "max_output_tokens": 384,
                "recovery_sha256": hashlib.sha256(Path(repair_rejected.__code__.co_filename).read_bytes()).hexdigest()}
    if (output / "manifest.json").is_file() and json.loads((output / "manifest.json").read_text()) != manifest:
        raise ValueError("Recovery manifest changed")
    save(output / "manifest.json", manifest)
    model, rows = local_model(), []
    for case in json.loads((HERE / "cases.json").read_text(encoding="utf-8")):
        prior = frozen / case["id"] / "full"
        previous = [json.loads(line) for line in (prior / "trace/events.jsonl").read_text(encoding="utf-8").splitlines()]
        rejected = next((e for e in previous if e["event"] == "proposal_error"), None)
        dest = output / case["id"]
        if (dest / "result.json").is_file():
            rows.append(json.loads((dest / "result.json").read_text(encoding="utf-8")))
            continue
        if rejected is None:
            rows.append({"task": case["id"], "eligible": False})
            continue
        events = EventLog(dest / "trace")
        with tempfile.TemporaryDirectory() as tmp:
            manager, first, p1 = seed(case, Path(tmp), events)
            public_result = TestResult(**json.loads((prior / "draft.json").read_text(encoding="utf-8")))
            if p1.revision != public_result.revision:
                raise ValueError("Could not reconstruct the original candidate revision")
            ctx = context(case, p1.revision, source(case, "draft"))
            service = PatchService(manager, model)
            diag = service.observe(public_result, ctx, first.diff, [])
            assert isinstance(diag, Diagnosis)
            events.record("prior_rejection", candidate_revision=p1.revision, error=rejected["error"])
            final, error = p1, ""
            try:
                candidate = repair_rejected(service, IssueContext(case["issue"]), ctx, ctx.snippets[0], diag,
                                            rejected["error"], Budget(1))
                final = manager.apply(candidate)
            except (ValueError, TypeError, KeyError, FormatError) as exc:
                error = f"{type(exc).__name__}: {exc}"
            text = manager.read(final.revision, "subject.py")
            after = probe(case, final.revision, text, case["visible"], image, public_result.before_status)
            held = probe(case, final.revision, text, json.loads((HERE / "holdout.json").read_text())[case["id"]], image)
            (dest / "prediction.patch").write_bytes(manager.export(manager.base_revision, final.snapshot_id).encode())
            events.record("scored", visible=after.statuses, holdout=held.statuses)
            usage = next(e for e in (json.loads(s) for s in (events.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()) if e["event"] == "model_call")
            row = {"task": case["id"], "eligible": True, "applied": final.revision != p1.revision, "error": error,
                   "resolved_dev": not error and after.returncode == held.returncode == 0,
                   "visible": after.statuses, "holdout": held.statuses, "usage": usage}
            save(dest / "result.json", row)
            rows.append(row)
            print(case["id"], row["resolved_dev"], error, flush=True)
    eligible = [r for r in rows if r["eligible"]]
    save(output / "summary.json", {"tasks": len(rows), "eligible": len(eligible), "additional_calls": len(eligible),
         "applied": sum(r["applied"] for r in eligible), "resolved_dev": sum(r["resolved_dev"] for r in eligible),
         "input_tokens": sum(r["usage"]["input_tokens"] for r in eligible),
         "output_tokens": sum(r["usage"]["output_tokens"] for r in eligible), "rows": rows})


if __name__ == "__main__":
    typer.run(main)
