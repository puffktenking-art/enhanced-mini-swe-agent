import json
import time
import httpx
import pytest

from a7lite.agent import Agent
from a7lite.evidence import ProgressTracker, diagnose_check, qualify_check, select_frontier
from a7lite.features import resolve
from a7lite.issue.parser import parse as parse_issue
from a7lite.issue.quality import coverage_gap, packages, recommend, validate_probe
from a7lite.navigation.context import FollowUp, Navigation
from a7lite.patch.diagnosis import CheckLog, changed_regions, classify, parse as parse_log
from a7lite.verification import Checks, verdict
from a7lite.workspace import Workspace, digest

SOURCE = {
    "pkg/__init__.py": "",
    "pkg/core.py": (
        "class Service:\n"
        "    def __init__(self, fmt=None):\n"
        "        self.fmt = fmt\n\n"
        "    def run(self, x):\n"
        "        return x + 1\n\n"
        "    def format_val(self, opts=None):\n"
        "        return self.fmt or getattr(opts, 'dateformat')\n"
    ),
    "pkg/tests/test_core.py": (
        "from pkg.core import Service\n\n"
        "def test_run_service():\n"
        "    assert Service().run(1) == 2\n"
    ),
}
TASK = {
    "repo": "demo/pkg",
    "problem_statement": (
        "`Service.format_val` raises AttributeError when opts is None.\n"
        "Actual: AttributeError: 'NoneType' object has no attribute 'dateformat'\n"
        "Expected: Service.format_val() should fall back to default format without raising.\n"
        'File "pkg/core.py", line 9, in format_val'
    ),
}
CFG = {
    "max_steps": 14, "max_checks": 10, "seconds": 240, "model": "deepseek-flash",
    "peak": [2, .04, 8], "off_peak": [1, .02, 4], "max_output": 1536,
}


def ignore(*a, **kw):
    pass


def tool(name, **kw):
    return {"role": "assistant", "tool_calls": [{"id": "t1", "function": {
        "name": name, "arguments": json.dumps(kw)}}]}


class Script:
    calls = 0

    def __init__(self, messages):
        self.messages = iter(messages)

    def query(self, *args):
        self.calls += 1
        return next(self.messages)


def test_feature_switches():
    assert resolve("v0", "full") == frozenset()
    assert "rank" in resolve("b", "search")
    assert "probe" not in resolve("full", "search")
    assert "b46" not in resolve("full", "loop") and "evidence" not in resolve("full", "loop")
    assert resolve("full", "basic") == frozenset({"validate", "recover"})
    assert "review" not in resolve("full", "full", disable="review")
    assert "parse" in resolve("v0", "full", enable="parse")
    with pytest.raises(ValueError):
        resolve("v0", "full", enable="unknown_flag")
    with pytest.raises(ValueError):
        resolve("v0", "full", enable="links")


def test_issue_parse_and_quality():
    ctx = parse_issue(TASK["problem_statement"])
    assert "Service.format_val" in ctx.symbols
    assert "pkg/core.py" in ctx.paths
    assert "AttributeError" in ctx.actual
    assert "fall back" in ctx.expected

    nav = Navigation(SOURCE)
    hits, _ = nav.initial(TASK["problem_statement"], trace=True)
    assert hits[0]["symbol"] == "Service.format_val"
    recs = recommend(nav, TASK["problem_statement"], hits)
    assert "pkg/tests/test_core.py::test_run_service" in recs

    allowed = packages(SOURCE)
    assert "pkg" in allowed
    validate_probe("from pkg.core import Service\nclass Sub(Service):\n    pass\ns = Sub()\nassert s.run(1) == 2\n", allowed)
    with pytest.raises(ValueError):
        validate_probe("assert True\n", allowed)
    with pytest.raises(ValueError):
        validate_probe("from pkg.core import Service\nx = Service()\nassert x == x\n", allowed)

    patch = "+        fmt = getattr(opts, 'dateformat', None) or 'iso'\n"
    assert coverage_gap(patch, ["s = Service(); assert s.format_val(None) == 'iso'"])
    assert not coverage_gap(patch, ["class O: dateformat = 'custom'\ns = Service(); assert s.format_val(O()) == 'custom'"])


def test_navigation_and_followup():
    nav = Navigation(SOURCE, focus=True, links=True)
    hits, text = nav.initial(TASK["problem_statement"], trace=True)
    assert "Service.format_val" in text
    fu = FollowUp(hits)
    fu.mark_read("pkg/core.py", 8, 4)  # already read format_val, not Service.run (lines 5-6)
    assert fu.suggest(nav, [("/testbed/pkg/core.py", 6, "run")]) == ["pkg/core.py:5-6 Service.run"]
    assert fu.suggest(nav, [("/testbed/pkg/core.py", 6, "run")]) == []  # same frame not repeated


def test_workspace_validate_and_recover():
    ws = Workspace(SOURCE, validate_edit=True, recover_edit=True)
    with pytest.raises(ValueError):
        ws.edit("pkg/core.py", "return x + 1", "return x + 1  # inert comment")
    # Indentation drift around full method definition is recovered by C validator.
    ws.edit(
        "pkg/core.py",
        "def run(self, x):\n    return x + 1\n",
        "def run(self, x):\n    return x + 2\n",
    )
    assert "+        return x + 2" in ws.diff()


def test_diagnosis_and_evidence_qualification():
    setup_fail = {
        "status": "fail",
        "returncode": 1,
        "output": 'Traceback (most recent call last):\n  File "probe.py", line 4, in <module>\nTypeError: missing arg\n',
    }
    ok, reason = qualify_check("issue", "probe", setup_fail)
    assert not ok and "setup" in reason.lower()

    ok2, reason2 = qualify_check("issue", "probe", {"status": "pass", "output": "ok"})
    assert not ok2 and "passed on original" in reason2.lower()

    ok3, reason3 = qualify_check("control", "probe", {"status": "fail", "output": "AssertionError"})
    assert not ok3 and "control check" in reason3.lower()

    repo_fail = {
        "status": "fail",
        "returncode": 1,
        "output": 'Traceback (most recent call last):\n  File "probe.py", line 3, in <module>\n'
                  '  File "/testbed/pkg/core.py", line 9, in format_val\nAttributeError: bad\n',
    }
    ok4, _ = qualify_check("issue", "probe", repo_fail)
    assert ok4
    diag = diagnose_check(repo_fail, "--- a/pkg/core.py\n+++ b/pkg/core.py\n@@ -8,2 +8,2 @@\n- a\n+ b\n")
    assert diag["error_type"] == "AttributeError"
    assert diag["hit_changed_region"] is True
    assert any("pkg/core.py:9" in loc for loc in diag["repo_locations"])


def test_frontier_preserves_stronger_earlier_snapshot():
    ws = Workspace(SOURCE)
    ws.edit("pkg/core.py", "return self.fmt or getattr(opts, 'dateformat')", "return self.fmt or (getattr(opts, 'dateformat') if opts else 'iso')")
    diff_v1 = ws.diff()
    ws.edit("pkg/core.py", "else 'iso'", "else 'bad'")
    diff_v2 = ws.diff()

    checks = Checks(TASK, 10, time.monotonic() + 120, ignore, runner=lambda *a: {"status": "pass"})
    # Seed cache: v1 fixes 2 issue checks + 1 control; v2 fixes only 1 issue check + 1 control (both coarsely VERIFIED).
    checks.specs = {("probe", "issue1"): "issue", ("probe", "issue2"): "issue", ("probe", "ctrl"): "control"}
    for sha, i1, i2, c1 in [
        (digest(""), "fail", "fail", "pass"),
        (digest(diff_v1), "pass", "pass", "pass"),
        (digest(diff_v2), "pass", "fail", "pass"),
    ]:
        checks.cache[(sha, "probe", "issue1")] = {"status": i1}
        checks.cache[(sha, "probe", "issue2")] = {"status": i2}
        checks.cache[(sha, "probe", "ctrl")] = {"status": c1}

    chosen, reason = select_frontier(ws, checks, verdict, use_frontier=True)
    assert chosen == "v1" and "frontier" in reason.lower()


def test_untested_draft_never_overrides_tested_snapshot():
    for use_frontier in (False, True):
        ws = Workspace(SOURCE)
        ws.edit("pkg/core.py", "return x + 1", "return helper_missing(x)")
        diff_v1 = ws.diff()
        ws.edit("pkg/core.py", "return helper_missing(x)", "return x + 2")
        diff_v2 = ws.diff()
        assert ws.active == "v2"

        checks = Checks(TASK, 10, time.monotonic() + 120, ignore, runner=lambda *a: {"status": "pass"})
        checks.specs = {("probe", "issue1"): "issue"}
        checks.cache[(digest(""), "probe", "issue1")] = {"status": "fail"}
        checks.cache[(digest(diff_v2), "probe", "issue1")] = {"status": "fail"}
        assert digest(diff_v1) != digest(diff_v2)

        chosen, _ = select_frontier(ws, checks, verdict, use_frontier=use_frontier)
        assert chosen == "v2"


def test_mini_deepseek_adapter_offline(tmp_path):
    import sys
    from pathlib import Path
    scripts_dir = Path(__file__).resolve().parents[1] / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    from run_mini_dev import DeepSeekMiniModel
    from minisweagent.agents.default import DefaultAgent
    from minisweagent.exceptions import Submitted

    usage = dict(prompt_tokens=120, prompt_cache_hit_tokens=60, completion_tokens=20)
    replies = iter([
        {
            "role": "assistant",
            "content": "Checking status",
            "tool_calls": [{"id": "c1", "type": "function",
                            "function": {"name": "bash", "arguments": '{"command": "echo hi"}'}}],
        },
        {
            "role": "assistant",
            "content": "Submitting",
            "tool_calls": [{"id": "c2", "type": "function",
                            "function": {"name": "bash", "arguments": '{"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"}'}}],
        },
    ])

    def transport_handler(request):
        assert request.url.host == "api.deepseek.com"
        body = json.loads(request.content)
        assert body["thinking"]["type"] == "disabled"
        assert body["tools"][0]["function"]["name"] == "bash"
        return httpx.Response(200, json={"usage": usage, "choices": [{"finish_reason": "tool_calls", "message": next(replies)}]})

    class FakeEnv:
        def get_template_vars(self):
            return {"cwd": "/testbed"}

        def serialize(self):
            return {"info": {"config": {"environment": {}}}}

        def execute(self, action):
            if "COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT" in action["command"]:
                raise Submitted({"role": "exit", "content": "--- a/x.py\n+++ b/x.py\n",
                                 "extra": {"exit_status": "Submitted", "submission": "--- a/x.py\n+++ b/x.py\n"}})
            return {"output": "hi\n", "returncode": 0, "exception_info": ""}

    model = DeepSeekMiniModel(
        "sk-mock", CFG, 1.0,
        "{{output.output}}", "{{error}}",
        transport=httpx.MockTransport(transport_handler),
    )
    try:
        agent = DefaultAgent(
            model, FakeEnv(),
            system_template="sys",
            instance_template="{{task}}",
            step_limit=10,
            cost_limit=1.0,
            output_path=tmp_path / "traj.json",
        )
        res = agent.run("fix bug")
        assert res["exit_status"] == "Submitted"
        assert "+++ b/x.py" in res["submission"]
        assert model.calls == 2 and model.cost > 0
    finally:
        model.close()


def test_v1_agent_end_to_end_with_evidence_and_coverage(tmp_path):
    def runner(task, patch, kind, body, timeout):
        if "broken_setup" in body:
            return {"status": "fail", "returncode": 1,
                    "output": 'Traceback (most recent call last):\n  File "probe.py", line 2, in <module>\nNameError: x\n'}
        if "dateformat" in body and "'custom'" in body:
            ok = "getattr(opts, 'dateformat')" in patch
            return {"status": "pass" if ok else "fail", "returncode": 0 if ok else 1, "output": ""}
        if "format_val(None)" in body:
            ok = "if opts else" in patch
            return {"status": "pass" if ok else "fail", "returncode": 0 if ok else 1,
                    "output": "" if ok else 'File "/testbed/pkg/core.py", line 9, in format_val\nAttributeError\n'}
        return {"status": "pass", "returncode": 0, "output": "1 passed"}

    model = Script([
        # 1. Edit adds a getattr fallback with default 'iso'.
        tool("edit", path="pkg/core.py",
             old="return self.fmt or getattr(opts, 'dateformat')",
             new="return self.fmt or (getattr(opts, 'dateformat', None) if opts else 'iso')"),
        # 2. Broken setup probe passes AST check, then is rejected on base without wasting a candidate run.
        tool("check", kind="probe", body="from pkg.core import Service\nr = Service().run(broken_setup)\nassert r == 2\n", role="issue"),
        # 3. Valid issue probe passes on candidate, fails on base.
        tool("check", kind="probe", body="from pkg.core import Service\nassert Service().format_val(None) == 'iso'\n", role="issue"),
        # 4. Control check passes on both.
        tool("check", kind="pytest", body="pkg/tests/test_core.py::test_run_service", role="control"),
        # 5. First submit catches coverage_gap on getattr fallback!
        tool("submit"),
        # 6. Agent adds non-default option probe and resubmits.
        tool("check", kind="probe",
             body="from pkg.core import Service\nclass O: dateformat = 'custom'\nassert Service().format_val(O()) == 'custom'\n",
             role="issue"),
        tool("submit"),
    ])
    agent = Agent(TASK, SOURCE, CFG, "full", model, tmp_path, ignore, runner, variant="full")
    patch, summary = agent.run()
    assert summary["verification"] == "VERIFIED"
    assert summary["variant"] == "full"
    assert len(agent.checks.rejected) == 1
    assert agent.retry == 1
    assert agent.checks.runs == 7
