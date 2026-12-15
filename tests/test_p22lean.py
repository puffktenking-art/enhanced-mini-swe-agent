import json

import httpx
import pytest

from a7lite.agent import Agent, tools_for
from a7lite.deepseek import Flash, StopRun
from a7lite.features import resolve
from a7lite.verification import command


ENABLE = "manual,behavior,p21,a_lite,lean"


def test_scope_of_lean_and_tool_schema():
    base = resolve("v2-diff", "full", ENABLE.removesuffix(",lean"))
    assert resolve("v2-diff", "full", ENABLE) == base | {"lean"}
    with pytest.raises(ValueError):
        resolve("v2-diff", "full", "lean")
    schemas = {x["function"]["name"]: x["function"]["parameters"] for x in tools_for("full", lean=True)}
    assert schemas["check"]["properties"]["role"]["enum"] == ["issue", "control"]
    assert schemas["search"]["properties"]["mode"]["enum"] == ["grep", "ranked"]
    assert "reread" not in schemas["read"]["required"]


def test_read_overlap_preserves_edits_and_explicit_reread(tmp_path):
    model = type("Model", (), {"calls": 0})()
    a = Agent(
        {"repo": "pkg", "problem_statement": "The function returns the wrong value."},
        {"pkg.py": "def f():\n    return 0\n"},
        {"seconds": 150, "max_steps": 22, "max_checks": 8},
        "full", model, tmp_path, lambda *a, **k: None, variant="v2-diff", enable=ENABLE,
    )

    def read_lines(**overrides):
        args = {"path": "pkg.py", "start": 1, "count": 2, **overrides}
        a.step({"role": "assistant", "tool_calls": [{
            "id": "tool", "function": {"name": "read", "arguments": json.dumps(args)}
        }]})
        return a.messages[-1]["content"]

    assert "return 0" in read_lines()
    assert "2 unchanged lines" in read_lines()
    assert "return 0" in read_lines(reread=True)
    a.dispatch("edit", {"path": "pkg.py", "old": "return 0", "new": "return 1"})
    new = read_lines()
    assert "1 unchanged lines" in new and "return 1" in new
    with pytest.raises(ValueError, match="fields"):
        a.dispatch("check", {"kind": "probe", "role": "issue", "body": "assert True", "oops": 1})
    with pytest.raises(ValueError, match="issue or control"):
        a.dispatch("check", {"kind": "probe", "role": "test", "body": "assert True"})


def test_lean_probe_and_pytest_syntax():
    nested = "from contextlib import nullcontext\nwith nullcontext('abc') as value:\n    assert value == 'abc'"
    with pytest.raises(ValueError, match="top-level"):
        command("probe", nested)
    assert "A7_PROBE_ASSERTIONS_PASSED" in command("probe", nested, lean=True)
    with pytest.raises(ValueError, match="observable"):
        command("probe", "assert True", lean=True)
    assert "test_file.py::test_func[param-2]" in command(
        "pytest", "tests/test_file.py::test_func[param-2]", lean=True
    )
    assert "'good and not bad'" in command("pytest", "tests/test_file.py -k 'good and not bad'", lean=True)
    for body in ("../test.py", "/test_file.py", "test_file.py --override-ini x=y", "test_file.py -k '$(echo x)'"):
        with pytest.raises(ValueError):
            command("pytest", body, lean=True)


@pytest.mark.parametrize("request_limit, retry", [(2, True), (1, False)])
def test_timeout_retry_preserves_reserve_and_respects_cap(monkeypatch, request_limit, retry):
    monkeypatch.setattr("a7lite.deepseek.time.sleep", lambda _: None)
    events = []
    seen = []

    def fake(req):
        seen.append(req)
        if len(seen) == 1:
            raise httpx.ReadTimeout("mock timeout", request=req)
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": "OK"}}],
                                        "usage": {"prompt_tokens": 10, "completion_tokens": 2},
                                        "model": "deepseek-flash"})

    cfg = dict(model="deepseek-flash", max_output=100, max_steps=request_limit,
               peak=[2, .04, 8], off_peak=[1, .02, 4], retry_transient=True)
    model = Flash("fake-key", cfg, 1, lambda e, **kw: events.append((e, kw)), httpx.MockTransport(fake))
    try:
        if retry:
            assert model.query([], [], 120)["content"] == "OK"
        else:
            with pytest.raises(StopRun, match="ReadTimeout"):
                model.query([], [], 120)
        first, meta = events[0]
        assert first == "api_attempt_failed" and meta["possible_charge"] and meta["retry"] == retry
        assert model.reserved >= meta["reserved_cny"] > 0
        assert len(seen) == model.calls == request_limit
    finally:
        model.close()
