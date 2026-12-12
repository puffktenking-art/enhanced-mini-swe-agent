from pathlib import Path

import pytest

from minisweagent.enhanced.guidance import GUARDED, GuidedAgent, guidance
from minisweagent.enhanced.repository.retrieval import RepositoryIndex
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.repository.v4.signals import grounded_lines
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output


@pytest.mark.parametrize(
    ("command", "text", "level", "expected"),
    [
        ("python run.py", "/testbed/core.py:10: UserWarning: abc\n  warnings.warn(msg)", "low", ""),
        ("sed -n '1,20p' body.py", "core.py:18: class FileReader:", "low", ""),
        ("git diff", "+++ b/a.py\n+ def target_fn(x):", "medium", ""),
        ("rg -n target", "core.py:10: def target_fn(x):", "medium", "core.py:10"),
        ("cd /testbed && git grep -n clip", "lib/core.py:6: clip()", "low", "lib/core.py:6"),
        ("rg -n foo", "core.py:13: foo()", "high", ""),
        ("grep -n foo", "a.py:3: foo\n" * 5, "low", ""),
        (
            "python -",
            '  File "/testbed/lib/reader.py", line 24, in load\nTypeError: not readable',
            "high",
            "/testbed/lib/reader.py:24",
        ),
        ("pytest", "lib/f.py:33: in run\nE    AssertionError: failed", "medium", "lib/f.py:33"),
        ("python -", "bogus.py:12: UserWarning: old\nValueError: failed", "low", ""),
    ],
)
def test_grounded_lines(command, text, level, expected):
    assert grounded_lines(command, text, confidence=level) == expected


def test_warnings_do_not_consume_the_real_traceback_budget(tmp_path: Path):
    if not local_encoding():
        pytest.skip("Requires o200k_base")
    (tmp_path / "body.py").write_text("def parse_stream():\n    raise ValueError('bad')\n", encoding="utf-8")
    task = "unexpected error"
    hints = guidance(RepositoryIndex.create(tmp_path, "base"), task, GUARDED)
    commands = [
        "echo 'body.py:2: RuntimeWarning: parse_stream()'",
        "echo '  File \"body.py\", line 2, in parse_stream'; echo 'ValueError: bad'; false",
        "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT",
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": c}], 0) for c in commands])
    agent = GuidedAgent(
        model,
        LocalEnvironment(cwd=str(tmp_path)),
        hints=hints,
        system_template="repair",
        instance_template="{{task}}",
        step_limit=3,
    )
    assert agent.run(task)["exit_status"] == "Submitted"
    assert len(hints.follow.updates) == 1
    index = next(i for i, m in enumerate(agent.messages) if m.get("extra", {}).get("source") == "b42_follow_up")
    assert "ValueError: bad" in agent.messages[index - 1]["content"]
    assert "body.py:1 parse_stream" in agent.messages[index]["content"]
