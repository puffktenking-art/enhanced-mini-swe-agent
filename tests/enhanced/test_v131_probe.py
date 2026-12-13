# ruff: noqa: PT006 -- parameter names follow AGENTS.md.
import ast
import json
from pathlib import Path

import pytest

from experiments.v131.probe import PRELUDE, run_check, validate_check


@pytest.mark.parametrize(
    ("script",),
    [
        ("import target as alias\nresult=alias.calculate(1)\nassert result == 2",),
        ("from target.io import transform as apply\nassert apply('x') == 'X'",),
        (
            "from target.io import format_file\npath = fixture('nested/input.txt', 'café')\n"
            "format_file(path)\nassert contents(path) == 'CAFÉ'.encode('utf8')",
        ),
    ],
)
def test_exercise_project_imports_and_preserve_check_locations(script: str) -> None:
    validate_check(script, {"target"})
    tree = ast.parse(PRELUDE + script, feature_version=(3, 6))
    assert isinstance(tree.body[-1], ast.Assert)
    assert tree.body[-1].lineno - PRELUDE.count("\n") == len(script.splitlines())


@pytest.mark.parametrize(
    ("script",),
    [
        ("import target\ntarget.compute()",),
        ("import target\nassert 2 == 2",),
        ("import target\ntarget.compute()\nassert 1 == 1",),
        ("import target\nx=target.compute()\nassert x == x",),
        ("import target\nx=target.compute()\nassert True",),
        ("import math\nassert math.sqrt(4) == 2",),
        ("import target\nassert len(fixture('a')) > 0",),
        ("from target import test\nassert target_no_import(1)",),
        ("from target import compute as f\nimport os\nassert f(1)",),
        ("import target\nassert target.compute(open('sensitive'))",),
        ("import target\nassert target.compute(fixture.__globals__)",),
        ("import target\nassert target.compute()\n" + "#" * 6000,),
    ],
)
def test_reject_no_project_call_no_observation_or_disallowed_operation(script: str) -> None:
    with pytest.raises(ValueError):
        validate_check(script, {"target"})


def test_invalid_input_and_unsupported_environment_are_closed_redacted_and_exclusive(tmp_path: Path) -> None:
    for i, script in enumerate(
        ("import target\nassert target.compute(open('private'))", "import target\nassert target.x()")
    ):
        out = tmp_path / "out" / str(i)
        result = run_check(None, script, {"target"}, out)
        path = out / "probe.json"
        saved = path.read_bytes()
        assert (
            result
            == json.loads(saved)
            == {"status": "probe_error", "line": 0, "error": "ValidationError", "assertions": 0}
        )
        assert list(out.iterdir()) == [path]
        assert b"private" not in saved
        with pytest.raises(FileExistsError):
            run_check(None, "import target\nassert target.f()", {"target"}, out)
        assert path.read_bytes() == saved
