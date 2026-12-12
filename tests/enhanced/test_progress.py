import pytest

from minisweagent.enhanced.guidance import LINKED, GuidedAgent, guidance
from minisweagent.enhanced.repair.progress import MARKER, ProgressGuard, ProgressMixin
from minisweagent.enhanced.repository.retrieval import RepositoryIndex
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output


def test_guard_does_not_interrupt_new_evidence_or_stale_repetitions():
    guard = ProgressGuard()
    for i in range(15):
        assert not guard.observe(i, "cat file.py", str(i), 0)
    assert not guard.events
    assert not guard.observe(16, "echo 1", "1", 0)
    assert not guard.observe(17, "echo 1", "1", 0)
    for i in range(10):
        assert not guard.observe(18 + i, "echo 0", str(i), 0)
    assert not guard.observe(28, "echo 1", "1", 0)


def test_alarm_is_bounded_and_cannot_be_triggered_by_output_alone():
    guard = ProgressGuard()
    assert not guard.observe(1, "cat data", MARKER, 0)
    assert guard.observe(2, "echo " + MARKER, "preview\n" + MARKER + "\npatch", 0)
    for i in range(3, 100):
        guard.observe(i, "git diff", "diff --git a/x b/x", 0)
    assert [e["reason"] for e in guard.events] == ["unrecognized_submission", "repeated_action"]


class Guarded(ProgressMixin, GuidedAgent):
    pass


def test_guard_intervenes_once_between_complete_turns(tmp_path):
    if not local_encoding():
        pytest.skip("Requires o200k_base")
    (tmp_path / "data.py").write_text("answer = 1\n", encoding="utf-8")
    hints = guidance(RepositoryIndex.create(tmp_path, "original"), "unexpected failure", LINKED)
    commands = [
        "echo patch > patch.txt",
        "cat patch.txt",
        "cat patch.txt",
        "cat patch.txt",
        f"echo {MARKER} && cat patch.txt",
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": c}], 0) for c in commands])
    agent = Guarded(
        model, LocalEnvironment(cwd=str(tmp_path)), hints=hints, system_template="fix", instance_template="{{task}}"
    )
    assert agent.run("task")["submission"].strip() == "patch"
    assert [e["step"] for e in agent.serialize()["info"]["b46_progress"]] == [4]
    assert agent.n_calls == 5
    events = [m for m in agent.messages if m.get("extra", {}).get("source") == "b46_progress"]
    assert len(events) == 1 and MARKER in events[0]["content"]
