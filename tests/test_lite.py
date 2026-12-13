import json
import time
import httpx
import pytest

from a7lite.workspace import Workspace, digest
from a7lite.retrieval import Index
from a7lite.deepseek import Flash, StopRun, fee
from a7lite.verification import Checks, verdict
from a7lite.agent import Agent

SOURCE = {"pkg.py": "def get():\n    return 0\n\ndef caller():\n    return get()\n", "tests/test_get.py": "assert True\n"}
TASK = {"repo": "demo/example", "problem_statement": "get() should return 1"}
CFG = {"max_steps": 12, "max_checks": 8, "seconds": 240, "model": "deepseek-flash",
       "peak": [2, .04, 8], "off_peak": [1, .02, 4], "max_output": 1536}


def ignore(*a, **kw):
    pass


def test_edit():
    w = Workspace(SOURCE)
    for path in ("../../secrets/deepseek.txt", "tests/test_get.py"):
        with pytest.raises(ValueError):
            w.edit(path, "True", "False")
    with pytest.raises(ValueError):
        w.edit("pkg.py", "return 0", "return (")
    w.edit("pkg.py", "return 0", "return 1")
    assert "+    return 1" in w.diff()
    w.restore("base")
    assert not w.diff() and "return 0" in SOURCE["pkg.py"]


def test_ranking():
    idx = Index(SOURCE)
    assert idx.find("get()")[0]["symbol"] == "get"
    assert idx.related("pkg.py", "get")["possible_callers"][0]["symbol"] == "caller"


@pytest.mark.parametrize("before,after,want", [
    ("pass", "fail", "REGRESSION"), ("fail", "fail", "FAILED"),
    ("unknown", "pass", "UNKNOWN"), ("pass", "pass", "UNKNOWN"), ("fail", "pass", "VERIFIED")])
def test_status(before, after, want):
    assert verdict([dict(role="issue", before=before, after=after),
                    dict(role="control", before="pass", after="pass")]) == want


def runner(task, patch, kind, body, timeout):
    if body == "assert control":
        ok = "+    return 2" not in patch
    else:
        ok = "+    return 1" in patch
    return {"status": "pass" if ok else "fail"}


def test_cache_and_snapshot():
    checks = Checks(TASK, 8, time.monotonic()+120, ignore, runner)
    for _ in range(2):
        checks.run("s", "probe", "assert answer", "issue")
    assert checks.runs == 2
    assert checks.status("other") == "UNKNOWN"


def tool(name, **kw):
    return {"role": "assistant", "tool_calls": [{"id": "a", "function": {
        "name": name, "arguments": json.dumps(kw)}}]}


class Script:
    calls = 0

    def __init__(self, messages):
        self.messages = iter(messages)

    def query(self, *args):
        self.calls += 1
        return next(self.messages)


def test_loop_repair(tmp_path):
    model = Script([tool("edit", path="pkg.py", old="return 0", new="return 2"),
                    tool("check", kind="probe", body="assert answer", role="issue"),
                    tool("check", kind="probe", body="assert control", role="control"), tool("submit"),
                    tool("edit", path="pkg.py", old="return 2", new="return 1"), tool("submit")])
    agent = Agent(TASK, SOURCE, CFG, "full", model, tmp_path, ignore, runner, variant="v0")
    patch, summary = agent.run()
    assert summary["verification"] == "VERIFIED" and agent.retry == 1
    assert digest(patch) == summary["sha256"] and summary["selected"] == "v2"


def test_fallback(tmp_path):
    agent = Agent(TASK, SOURCE, CFG, "full", Script([]), tmp_path, ignore, runner, variant="v0")
    agent.dispatch("edit", dict(path="pkg.py", old="return 0", new="return 1"))
    for role in ["issue", "control"]:
        agent.dispatch("check", dict(kind="probe", body="assert " + role, role=role))
    agent.dispatch("edit", dict(path="pkg.py", old="return 1", new="return 2"))
    agent.checks.refresh(agent.ws.diff())
    assert agent.status() == "REGRESSION"
    agent.select()
    assert agent.ws.active == "v1" and agent.status() == "VERIFIED"


def test_no_feedback_mode(tmp_path):
    agent = Agent(TASK, SOURCE, CFG, "search", Script([]), tmp_path, ignore, runner)
    with pytest.raises(ValueError):
        agent.dispatch("check", {})


def test_api_mock():
    usage = dict(prompt_tokens=100, prompt_cache_hit_tokens=90, completion_tokens=10)
    def reply(request):
        assert request.url.host == "api.deepseek.com"
        assert json.loads(request.content)["thinking"]["type"] == "disabled"
        return httpx.Response(200, json={"usage": usage, "choices": [
            {"finish_reason": "stop", "message": {"content": "ok"}}]})
    model = Flash("mock", CFG, 1, ignore, httpx.MockTransport(reply))
    assert model.query([], [], 60)["content"] == "ok"
    assert model.reserved == pytest.approx(fee(usage, CFG["peak"]))
    model.cap = .00001
    with pytest.raises(StopRun):
        model.query([], [], 60)
    assert model.calls == 1
    model.close()
