import hashlib
import os

import pytest
from b42_sources import read, sha, write
from b_budget import MAX_RUN, Ledger
from b_seal import PROTOCOL, bind
from b_swe_recover import UPSTREAM, export
from stage_team import BASELINE_B


def test_only_the_original_timed_out_submission_can_be_exported(tmp_path):
    key, issue = "test__example-13", "Changes on a second line\nare missing"
    folder = tmp_path / "runs/paid/h01" / key / "SWE-agent"
    m, t = folder / "manifest.json", folder / (key + ".traj")
    task = {"instance_id": key, "problem_statement": issue, "base_commit": "a" * 40, "image_id": "digest"}
    write(tmp_path / "bench/holdout01/tasks.json", [task])
    write(
        m,
        PROTOCOL
        | {
            "group": "h01",
            "arm": "SWE-agent",
            "instance_id": key,
            "split": "holdout01",
            "issue_sha256": hashlib.sha256(issue.encode()).hexdigest(),
            "versions": {"b": BASELINE_B},
            "revision": task["base_commit"],
            "pin": {"digest": task["image_id"]},
            "driver_sha256": "trial",
        },
    )
    ledger = Ledger(tmp_path / "accounting")
    ticket = ledger.reserve(f"h01/{key}/SWE-agent", 50000, "request", MAX_RUN)
    ledger.finish(ticket, {"prompt_tokens": 30, "completion_tokens": 5})
    trace = {
        "history": [{"role": "user", "content": "Task\n" + issue}],
        "trajectory": [{"action": "test"}],
        "info": {
            "exit_status": "submitted (exit_command_timeout)",
            "submission": "line 1\n\nline 2\n",
            "swe_agent_hash": UPSTREAM,
            "swe_agent_version": "1.1.0",
            "model_stats": {"tokens_sent": 30, "tokens_received": 5, "api_calls": 1, "instance_cost": 0.000045},
        },
    }
    write(t, trace)
    with pytest.raises(ValueError, match="digests"):
        export(tmp_path, key, sha(m), "x" * 64)
    for field, value in [("submission", None), ("exit_status", "exit_error"), ("swe_agent_hash", "other")]:
        write(t, trace | {"info": trace["info"] | {field: value}})
        with pytest.raises(ValueError, match="matching final"):
            export(tmp_path, key, sha(m), sha(t))
    write(t, trace | {"history": [{"role": "user", "content": "different question"}]})
    with pytest.raises(ValueError, match="matching final"):
        export(tmp_path, key, sha(m), sha(t))
    write(t, trace | {"trajectory": []})
    with pytest.raises(ValueError, match="ledger disagree"):
        export(tmp_path, key, sha(m), sha(t))
    assert not (folder / "result.json").exists() and not (folder / "prediction.patch").exists()
    write(t, trace)
    os.utime(t, (m.stat().st_mtime + 5, m.stat().st_mtime + 5))
    stamps = (sha(m), sha(t))
    export(tmp_path, key, *stamps)
    assert (folder / "prediction.patch").read_bytes() == b"line 1\n\nline 2\n"
    result = read(folder / "result.json")
    assert result["swe"]["filemap"] is None and result["autosubmission_export"]["trajectory_sha256"] == stamps[1]
    control = {"instance_id": key, "base": task["base_commit"], "image": "digest", "eligible": True}
    files, signature = bind(folder, ledger, task, control)
    assert files[t.name] == stamps[1] and signature[2] == UPSTREAM
    with pytest.raises(ValueError, match="Cannot replace"):
        export(tmp_path, key, *stamps)
    assert (sha(m), sha(t)) == stamps and ledger.summary()["requests"] == {"charged": 1}
