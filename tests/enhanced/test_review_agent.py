import shutil
import subprocess
from pathlib import Path

import pytest

from minisweagent.enhanced.guidance import COMBINED, guidance
from minisweagent.enhanced.repair.review import Check, EvidenceController, Kind, Status, digest
from minisweagent.enhanced.repository.retrieval import RepositoryIndex
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.review_agent import Assessment, ReviewedAgent
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output


def checkout(root: Path):
    root.mkdir()
    (root / "calc.py").write_bytes(b"def total():\n    return 0\n")
    for args in [
        ("init", "-q"),
        ("add", "calc.py"),
        ("-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "base"),
    ]:
        subprocess.run(["git", "-C", str(root), *args], check=True)
    return subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()


def issue_run(tmp_path: Path, values: list[int], *, fixed=False, require_more=False, max_revisions=1, actionable=True):
    if local_encoding() is None:
        pytest.skip("Requires o200k_base")
    original, work = tmp_path / "original", tmp_path / "work"
    rev = checkout(original)
    shutil.copytree(original, work)
    task = "total() must return two."
    hints = guidance(RepositoryIndex.create(original, rev), task, COMBINED)
    commands = []
    for n in values:
        commands.extend(
            [
                f"""python -c "from pathlib import Path; Path('calc.py').write_bytes(b'def total():\\n    return {n}\\n')" """,
                "git diff --binary HEAD > patch.txt",
                "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
            ]
        )
    commands.append("echo budget")
    model = DeterministicModel(outputs=[make_output("", [{"command": cmd}], 0) for cmd in commands])

    def verify(diff):
        # Run identical behavior and regression assertions in independent real checkouts.
        target = tmp_path / digest(diff)
        if not target.exists():
            shutil.copytree(original, target)
            subprocess.run(["git", "apply", "-"], input=diff.encode(), cwd=target, check=True)
        observations = []
        for name, condition in [("issue", "total() == 2"), ("stable", "total() >= 0")]:
            code = "from calc import total; assert " + condition
            states = []
            for folder in [original, target]:
                result = subprocess.run(["python", "-B", "-c", code], cwd=folder, capture_output=True)
                states.append(Status.FAIL if result.returncode else Status.PASS)
            kind = Kind.BEHAVIOR if name == "issue" else Kind.REGRESSION
            observations.append(Check(name, digest(diff), digest(code), digest(code), *states, kind, wrong_value=True))
        return Assessment(tuple(observations), True, actionable=actionable)

    required = frozenset({"issue", "boundary"} if require_more else {"issue"})
    control = EvidenceController(required, frozenset({"stable"}))
    agent = ReviewedAgent(
        model,
        LocalEnvironment(cwd=str(work)),
        hints=hints,
        judge=verify,
        controller=control,
        system_template="repair",
        instance_template="{{task}}",
        step_limit=len(commands),
        fixed=fixed,
        max_revisions=max_revisions,
    )
    return agent, agent.run(task)


@pytest.mark.parametrize("fixed", [False, True])
def test_revise_then_verify_real_diff(tmp_path, fixed):
    agent, result = issue_run(tmp_path, [1, 2], fixed=fixed)
    assert result["exit_status"] == "Submitted" and result["verification_status"] == "pass"
    assert "+    return 2" in result["submission"]
    assert agent.n_calls == 6
    assert len(agent.serialize()["info"]["b46_v7"]["reviews"]) == 2
    assert agent.controller.history[0].status == Status.FAIL
    assert agent.controller.history[-1].verified


def test_exhaustion_and_degraded_replacement_preserve_better_unverified_candidate(tmp_path):
    agent, result = issue_run(tmp_path, [2, -1], require_more=True)
    assert result["exit_status"] == "SubmittedUnverified"
    assert "+    return 2" in result["submission"]
    assert agent.reviews[-1]["decision"]["status"] == "fail"
    assert result["candidate"] == digest(result["submission"])


def test_no_known_bad_patch_is_labeled_verified(tmp_path):
    agent, result = issue_run(tmp_path, [1, -1])
    assert result["exit_status"] == "NoViableCandidate" and not result["submission"]
    assert not agent.controller.best


def test_retest_preserved_candidate_when_a_revision_regresses(tmp_path):
    agent, result = issue_run(tmp_path, [2, -1, 42], require_more=True, max_revisions=2)
    assert result["exit_status"] == "SubmittedUnverified"
    assert "+    return 2" in result["submission"]
    assert agent.n_calls == 6
    assert agent.reviews[-1]["restored"] == digest(result["submission"])
    assert agent.reviews[-1]["decision"]["status"] == "unknown"


def test_unavailable_check_does_not_spend_another_model_turn(tmp_path):
    agent, result = issue_run(tmp_path, [2, 4], require_more=True, actionable=False)
    assert result["exit_status"] == "SubmittedUnverified"
    assert agent.n_calls == 3
    assert result["candidate"] == digest(result["submission"])
