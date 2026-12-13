"""Exercise evidence routing, independence and delivery on real local tracked edits."""

import json
import subprocess
from pathlib import Path

import pytest

from experiments.v131.diagnose import additions, passed, request, route, valid
from experiments.v131.repair import VerifiedAgent
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output

RED = {"issue": "failed", "neighbor": "passed"}
GREEN = {"issue": "passed", "neighbor": "passed"}


@pytest.mark.parametrize(
    ("base", "current", "lost", "choice"),
    [
        (RED, RED, [], "challenge"),
        (RED, GREEN, ["test_working"], "challenge"),
        (RED, GREEN, [], "preserve"),
        (RED, {"issue": "passed", "neighbor": "failed"}, [], "challenge"),
        (RED, RED | {"neighbor": "probe_error"}, [], "unconfirmed"),
        (RED | {"issue": "probe_error"}, RED, ["test_working"], "unconfirmed"),
        (GREEN, RED, [], "unconfirmed"),
        (RED | {"neighbor": "failed"}, GREEN, [], "unconfirmed"),
        ({}, {}, [], "unconfirmed"),
    ],
)
def test_challenge_requires_a_clean_failure_and_a_real_control(base, current, lost, choice):
    assert route(base, current, lost) == choice
    assert passed(current) == (current == GREEN)


def test_check_author_does_not_see_drafts_or_receipts():
    row = {
        "problem_statement": "Preserve capitalization",
        "packages": ["formatting"],
        "current": "unique_old_source",
        "first": "unique_new_source",
        "instance_id": "private_id",
    }
    payload = request(row, "original source example")
    assert payload["store"] is False
    text = json.dumps(payload)
    assert row["problem_statement"] in text and "original source example" in text
    assert not any(row[k] in text for k in ("current", "first", "instance_id"))
    script = "from formatting import convert\nassert convert('Hi') == 'Hi'"
    plan = {"contract": "preserve case", "issue": script, "neighbor": script.replace("Hi", "a")}
    assert valid(plan, {"formatting"}) and not valid(plan | {"neighbor": script}, {"formatting"})
    assert not valid(plan | {"issue": "import os\nassert os.getcwd()"}, {"formatting"})


def test_diagnostic_locations_count_only_patched_lines_not_context():
    patch = """diff --git a/pkg/a.py b/pkg/a.py
--- a/pkg/a.py
+++ b/pkg/a.py
@@ -7,2 +7,4 @@
 a
-b
+# no code
+c
+d
@@ -42 +44 @@
-e
+f
diff --git a/pkg/b.py b/pkg/b.py
--- a/pkg/b.py
+++ b/pkg/b.py
@@ -1 +1 @@
-old
+new
"""
    assert additions(patch) == {"pkg/a.py": [9, 10, 44], "pkg/b.py": [1]}


def review(tmp_path: Path, commands: list[str]) -> tuple[VerifiedAgent, dict]:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "core.autocrlf", "false")
    source = tmp_path / "values.py"
    source.write_bytes(b"value=1\n")
    git("add", "values.py")
    git("-c", "user.name=fixture", "-c", "user.email=dev@example.invalid", "commit", "-qm", "start")

    def check(patch: str) -> dict:
        return {"eligible": "+value=3" in patch and source.read_text().strip() == "value=3"}

    outputs = [make_output("step", [{"command": cmd}], cost=0.001) for cmd in commands]
    agent = VerifiedAgent(
        DeterministicModel(outputs=outputs),
        LocalEnvironment(cwd=str(tmp_path)),
        check=check,
        step_limit=len(outputs),
        structured_issue=False,
        local_issue_analysis=False,
        visible_test_feedback=False,
    )
    return agent, agent.run("Expose value=3")


def test_wrong_behavior_can_be_corrected_after_refusal(tmp_path):
    agent, response = review(tmp_path, ["echo value=2 > values.py", "SUBMIT", "echo value=3 > values.py", "SUBMIT"])
    assert response["exit_status"] == "Submitted" and "+value=3" in response["submission"]
    assert [e["submission"] for e in agent.events if "submission" in e] == ["behavior_rejected", "unchanged"]
    assert [e["eligible"] for e in agent.reviewed.values()] == [False, True]


def test_refused_at_cutoff_is_not_silently_delivered(tmp_path):
    agent, response = review(tmp_path, ["echo value=2 > values.py", "SUBMIT"])
    assert response["exit_status"] == "LimitsExceeded" and not response["submission"]
    assert not agent.checkpoints["recovered"] and len(agent.reviewed) == 1
