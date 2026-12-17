import subprocess

import pytest

from minisweagent.enhanced.guidance import TRACE, Guidance
from minisweagent.enhanced.repair.adaptive import EMPTY, AdaptiveTraceAgent, AdaptiveWithoutFeedback, Pace, regression_hint
from minisweagent.enhanced.repair.progress import MARKER
from minisweagent.enhanced.repository.retrieval import RepoContext, RepositoryIndex, RetrievalHit
from minisweagent.enhanced.repository.v4.catalog import catalog
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output


def test_timing_noise_and_cycles_but_preserve_new_evidence():
    pace = Pace()
    for i in range(1, 4):
        assert not pace.observe(i, [("pytest", f"got {i} in 0.1s", 1)], EMPTY, 40 - i)
    for i in range(4, 7):
        note = pace.observe(i, [("pytest", f"1 failed in 0.{i}s", 1)], EMPTY, 40 - i)
    assert "No tracked diff" in note
    for i, name in enumerate("abab", 7):
        note = pace.observe(i, [(name, name, 0)], "a" * 64, 40 - i)
    assert "different hypothesis" in note
    assert [event["step"] for event in pace.events] == [6, 10]


def test_edit_resets_repeats_and_extends_check_window_without_changing_limits():
    pace = Pace()
    for i in range(1, 7):
        assert not pace.observe(i, [("git diff", "", 0)] * 4, str(i) * 64, 40 - i)
    for i in range(7, 10):
        assert not pace.observe(i, [("cat file", str(i), 0)], "6" * 64, 40 - i)
    assert "Verify" in pace.observe(10, [("cat file", "", 0)], "6" * 64, 30)
    assert "3 calls" in pace.observe(11, [("git diff", "", 0)], "7" * 64, 3)
    assert not pace.observe(12, [("git diff", "", 0)], "7" * 64, 2)
    assert [e["reason"] for e in pace.events] == ["verify", "reserve"]


def test_repeated_inspection_missing_snapshot_and_failed_submission():
    pace = Pace()
    for i in range(1, 4):
        note = pace.observe(i, [("git status", str(i), 0)], EMPTY, 40 - i)
    assert "untracked" in note
    for i in range(4, 7):
        assert not pace.observe(i, [("git diff", "", 0)], None, 40 - i)
    assert MARKER in pace.observe(7, [(f"echo {MARKER} && cat patch.txt", MARKER, 1)], None, 33)
    assert not pace.events[-1]["edited"]


def test_only_linked_public_tests_and_no_stale_nodes(tmp_path):
    (tmp_path / "api.py").write_text("def transform(data): return data * 2\n")
    (tmp_path / "test_api.py").write_text(
        "from api import transform\n"
        "def test_missing(): pass\n"
        + "".join(f"def test_n{i}(): assert transform({i}) == {i*2}\n" for i in range(3))
    )
    hit = RetrievalHit("api.py", "transform", 1, 1, 1.0, "", "")
    ranked = RepoContext("rev", [hit], 1, [], [], [])
    hints = Guidance(TRACE, ranked, "", 1, 0, "low", None)
    assert not regression_hint(hints)
    hints.tests = catalog(RepositoryIndex.create(tmp_path, "rev"), "Missing transform", ranked)
    tip = regression_hint(hints)
    assert tip.count("test_api.py::") == 2 and "test_missing" not in tip
    hints.ranked = RepoContext("other", [], 0, [], [], [])
    assert not regression_hint(hints)


@pytest.mark.parametrize(("agent_type", "feedback"), [(AdaptiveTraceAgent, True), (AdaptiveWithoutFeedback, False)])
def test_real_checkout_only_masks_identical_observation_before_source_edit(tmp_path, agent_type, feedback):
    (tmp_path / "data.py").write_text("value=0\n")
    (tmp_path / "long.txt").write_text("Z" * 900)
    for args in (["init", "-q"], ["add", "data.py"], ["-c", "user.name=dev", "-c", "user.email=x@x", "commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True)
    commands = [
        "cat long.txt", "cat long.txt", "echo value=1 > data.py", "cat long.txt",
        "git diff HEAD > patch.txt", f"echo {MARKER} && cat patch.txt",
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": c}], 0.01) for c in commands])
    hints = Guidance(TRACE, RepoContext("rev", [], 0, [], [], []), "", 0, 0, "low", None)
    agent = agent_type(
        model, LocalEnvironment(cwd=str(tmp_path)), hints=hints, system_template="fix", instance_template="{{task}}",
        step_limit=8, cost_limit=0.30,
    )
    assert "+value=1" in agent.run("task")["submission"]
    assert agent.pace.masked == 1 and agent.n_calls == len(commands)
    assert sum("Z" * 900 in m.get("content", "") for m in agent.messages) == 2
    if feedback:
        assert agent.pace.revision not in (None, EMPTY)
        assert any(e["reason"] == "reserve" for e in agent.pace.events)
    else:
        assert not agent.pace.events
        assert not any(m.get("extra", {}).get("source") == "b46_progress" for m in agent.messages)
    assert agent.remaining(0.25) == 1
