import json
import sys

import pytest

from a7lite.agent import Agent
from a7lite.features import resolve
from a7lite.verification_lite.revision import RevisionStore
from a7lite.workspace import digest


def test_p22a_cli_runs_check_with_current_docker_signature(tmp_path, monkeypatch):
    import run

    with (run.ROOT / "configs/dev.toml").open(encoding="utf-8") as fh:
        config = fh.read()
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs/dev.toml").write_text(
        config.replace("max_steps = 40", "max_steps = 1"), encoding="utf-8"
    )
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr(run, "read_key", lambda _root: "test-token")
    monkeypatch.setattr(run, "load_task", lambda *_: (
        {"repo": "pkg", "problem_statement": "handle(1) should return 2"},
        {"pkg.py": "def handle(x): return x\n"},
    ))
    monkeypatch.setattr(sys, "argv", [
        "run.py", "--live", "--api-provider", "direct", "--variant", "v2-diff",
        "--enable", "manual,behavior,p21,a_lite", "--task", "pkg__pkg-1",
    ])

    class Model:
        calls = tokens = cost = reserved = 0

        def __init__(self, *_args):
            pass

        def query(self, _messages, _tools, _seconds):
            self.calls += 1
            args = {"role": "issue", "kind": "probe", "body": "import pkg\nassert pkg.handle(1) == 2"}
            return {"role": "assistant", "tool_calls": [{
                "id": "check_1", "function": {"name": "check", "arguments": json.dumps(args)},
            }]}

        def close(self):
            pass

    invoked = []

    def docker_run(task, patch, kind, body, seconds, *, data):
        invoked.append((task["repo"], kind))
        return result(False)

    monkeypatch.setattr(run, "Flash", Model)
    monkeypatch.setattr(run, "docker_run", docker_run)

    assert run.main() == 0
    assert invoked == [("pkg", "probe")]
    eventlog, = tmp_path.glob("runs/*/pkg__pkg-1/events.jsonl")
    tool, = [e for e in map(json.loads, eventlog.read_text(encoding="utf-8").splitlines())
             if e["event"] == "tool"]
    assert json.loads(tool["output"])["classification"] == "REPRODUCED"


def make(tmp_path, runner, enable="manual,behavior,reconcile,refocus"):
    files = {
        "pkg.py": "def handle(x):\n    return helper(x)\n\ndef helper(x):\n    return x\n",
        "tests/test_pkg.py": "def test_handle():\n    assert True\n",
    }
    events = []
    agent = Agent(
        {"repo": "pkg", "problem_statement": "handle(1) should return 2"},
        files,
        {"seconds": 300, "max_checks": 12, "max_steps": 40},
        "full",
        None,
        tmp_path,
        lambda cat, **kw: events.append((cat, kw)),
        runner,
        variant="v2-diff",
        enable=enable,
    )
    return agent, events


def edit(agent):
    agent.dispatch("edit", {"path": "pkg.py", "old": "return x", "new": "return x+1"})


def result(ok, msg="AssertionError"):
    return {"status": "pass" if ok else "fail", "returncode": int(not ok), "output": "" if ok else msg}


def check(agent, body):
    return agent.dispatch("check", {"role": "issue", "kind": "probe", "body": body})


def control(agent):
    return agent.dispatch("check", {"role": "control", "kind": "pytest", "body": "tests/test_pkg.py"})


def test_stages(tmp_path):
    enabled = "manual,behavior,reconcile,refocus"
    assert resolve("v2-diff", "full", enabled) == resolve("v2-diff", "full") | set(enabled.split(","))
    with pytest.raises(ValueError):
        resolve("v2-lite46", "full", enabled)
    a, _ = make(tmp_path, lambda *x: result(True), "manual")
    assert "auto-submit" not in a.messages[0]["content"]
    assert "You decide" in a.messages[0]["content"]


def test_reproducing_on_base_and_manual_submit(tmp_path):
    a, _ = make(tmp_path, lambda t, p, k, b, s: result(bool(p) or k == "pytest"))
    probe = "import pkg\nassert pkg.handle(1)==2"
    assert check(a, probe)["classification"] == "REPRODUCED"
    assert control(a)["classification"] == "BASE_CONTROL"
    assert not a.checks.evidence_store.records
    edit(a)
    assert check(a, probe)["classification"] == "FIXED"
    assert control(a)["verdict"] == "VERIFIED"
    assert not a.done and a.checks.runs == 4
    assert a.dispatch("submit", {}) == "Submitted"
    assert a.checks.runs == 4


def test_refresh_stores_evidence_and_respects_limit(tmp_path):
    a, _ = make(tmp_path, lambda t, p, k, b, s: result(bool(p) or k == "pytest"))
    check(a, "import pkg\nassert pkg.handle(1)==2")
    control(a)
    edit(a)
    a.checks.limit = 3
    a.dispatch("submit", {})
    assert a.checks.runs == 3
    assert a._lite_summary(a.ws.diff())["issue_fixed"] == 1
    assert a.status() == "UNKNOWN"


def test_presence_alone_and_broad_suppression_are_weak(tmp_path):
    msg = 'File "probe.py", line 2, in <module>\nAssertionError: missing'
    a, _ = make(tmp_path, lambda t, p, k, b, s: result(bool(p) or k == "pytest", msg))
    edit(a)
    assert check(a, "import pkg\nassert hasattr(pkg,'handle')")["classification"] == "UNCERTAIN"
    assert control(a)["verdict"] == "UNKNOWN"
    a.dispatch(
        "edit",
        {
            "path": "pkg.py",
            "old": "return x+1",
            "new": 'import warnings\n    warnings.simplefilter("ignore")\n    return x+1',
        },
    )
    assert check(a, "import pkg\nassert pkg.handle(1)==2")["classification"] == "UNCERTAIN"


def test_conflict_keeps_history_and_never_claims_verified(tmp_path):
    msg = 'File "probe.py", line 3, in <module>\nAssertionError: 2'
    a, log = make(tmp_path, lambda t, p, k, b, s: result(k == "pytest" or (bool(p) and "==2" in b), msg))
    edit(a)
    first = "import pkg\nv=pkg.handle(1)\nassert v==3\nassert v>0"
    assert check(a, first)["classification"] == "PATCH_FAILURE"
    new = first.replace("==3", "==2")
    assert "conflicts" not in check(a, new.replace("(1)", "(9)"))
    assert "conflicts" not in check(a, new.split("\nassert v>0")[0])
    assert "conflicts" in check(a, new)
    assert control(a)["verdict"] == "UNKNOWN"
    assert a._lite_summary(a.ws.diff())["uncertain"] == 1
    assert a.checks.evidence_store.records[0]["classification"] == "PATCH_FAILURE"
    assert any(cat == "evidence_conflict" for cat, _ in log)
    assert a.dispatch("submit", {}) == "Submitted"


def test_control_regression_overrides_probe_error(tmp_path):
    msg = "File \"probe.py\", line 2, in <module>\nAttributeError: 'dict' object has no attribute 'data'"
    a, _ = make(tmp_path, lambda t, p, k, b, s: result(not p, msg))
    edit(a)
    r = a.dispatch("check", {"role": "control", "kind": "probe", "body": "import pkg\nassert pkg.handle(1).data"})
    assert r["classification"] == "REGRESSION"
    assert a.status() == "FAILED"


def test_recovery_does_not_reward_missing_tests(tmp_path):
    store = RevisionStore()
    patches = {"base": "", "v1": "tested", "v2": "untested", "v3": "broken"}
    for ver, cls in (("v1", "CONTROL_PASS"), ("v1", "PATCH_FAILURE"), ("v3", "REGRESSION")):
        store.record(
            digest(patches[ver]),
            "issue",
            "probe",
            cls,
            {"classification": cls, "valid": True, "signature": "sig", "summary": ""},
        )
    for active in ["v1", "v2", "v3"]:
        assert store.choose(patches, active)[0] == "v1"
    assert store.choose({"base": "", "v1": "x", "v2": "y"}, "v1")[0] == "v1"


def test_refocus_only_on_new_failure(tmp_path):
    a, log = make(
        tmp_path, lambda *args: result(False, 'File "/testbed/pkg.py", line 2, in handle\nAssertionError')
    )
    a.followup.seen = {("pkg.py", "handle")}
    edit(a)
    probe = "import pkg\nassert pkg.handle(1)==2"
    assert check(a, probe)["followup_locations"] == ["pkg.py:4-5 helper"]
    assert "followup_locations" not in check(a, probe)
    assert a.checks.runs == 2
    assert len([c for c, _ in log if c == "followup"]) == 1


def test_assertion_only_followup_and_helper_error(tmp_path):
    msg = (
        'File "/testbed/pkg.py", line 2, in handle\n'
        'File "probe.py", line 2, in helper\nValueError: invalid literal for int() with base 10'
    )
    a, _ = make(tmp_path, lambda t, p, k, b, s: result(False, msg if p and "int(" in b else "AssertionError"))
    a.followup.seen = {("pkg.py", "handle")}
    edit(a)
    bad = check(a, "import pkg\nassert int(pkg.handle(1))==2")
    assert bad["classification"] == "UNCERTAIN" and "followup_locations" not in bad
    good = check(a, "import pkg\nassert pkg.handle(1)==2")
    assert good["followup_locations"] == ["pkg.py:4-5 helper"]
