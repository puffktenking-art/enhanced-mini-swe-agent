import json

import pytest

from a7lite.agent import Agent
from a7lite.features import resolve
from a7lite.verification_lite.issue_match import matches_issue

ERROR = "TypeError: argument of type 'Thing' is not iterable"
ISSUE = "Allow membership\n" + ERROR.replace("Thing", "Thing3")
BODY = "from pkg import Thing\nt = Thing()\nassert 'a' in t"
ARGS = {"kind": "probe", "body": BODY, "role": "issue"}
FAIL = {"status": "fail", "output": 'Traceback (most recent call last):\n  File "probe.py", line 3, in <module>\n' + ERROR,
        "returncode": 1}
PASS = {"status": "pass", "output": "", "returncode": 0}


def make(tmp_path, candidate=PASS, variant="manual,behavior,p21"):
    files = {"pkg.py": "class Thing:\n    pass\n", "tests/test_pkg.py": "def test_pkg(): pass\n"}
    events = []
    agent = Agent(
        {"repo": "pkg", "problem_statement": ISSUE}, files,
        {"seconds": 300, "max_checks": 12, "max_steps": 40},
        "full", None, tmp_path, lambda cat, **kw: events.append((cat, kw)),
        lambda task, patch, kind, body, sec: candidate if patch else FAIL,
        variant="v2-diff", enable=variant,
    )
    return agent, events


def edit(a):
    a.dispatch("edit", {"path": "pkg.py", "old": "pass", "new": "def __iter__(self): return iter('a')"})


def test_control_and_ranking_unchanged(tmp_path):
    old, events = make(tmp_path, variant="manual,behavior")
    new, new_events = make(tmp_path)
    assert new.enabled == old.enabled | {"p21"}
    assert old.messages[1] == new.messages[1]
    assert [v for e, v in events if e == "retrieval"] == [v for e, v in new_events if e == "retrieval"]
    assert old.dispatch("check", ARGS)["classification"] == "INVALID_TEST"
    assert new.dispatch("check", {**ARGS, "role": "control"})["classification"] == "INVALID_TEST"
    for extra in ("reconcile", "refocus", "auto_submit", "review"):
        with pytest.raises(ValueError):
            resolve("v2-diff", "full", "manual,behavior,p21," + extra)


@pytest.mark.parametrize("issue,body", [
    ("Different error", BODY), (ISSUE.replace("Thing", "Other"), BODY),
    (ISSUE, BODY.replace("pkg", "unrelated")),
    (ISSUE, BODY.replace("t = Thing()", "t = None")),
    (ISSUE, BODY.replace("'a' in t", "Thing(bad=True)")),
    (ISSUE, BODY.replace("'a' in t", "t[0]")),
])
def test_unrelated_setup_is_not_a_reproduction(issue, body):
    assert not matches_issue(issue, body, FAIL, {"pkg"})


@pytest.mark.parametrize("candidate,expected", [(PASS, "FIXED"), (FAIL, "PATCH_FAILURE")])
def test_issue_evidence_and_manual_submission(tmp_path, candidate, expected):
    a, events = make(tmp_path, candidate)
    base = a.dispatch("check", ARGS)
    assert base["classification"] == "REPRODUCED" and base["candidate"] is None
    assert a.status() == "UNKNOWN"
    edit(a)
    assert a.dispatch("check", ARGS)["classification"] == expected
    assert not a.done and a.checks.runs == 2
    assert a.dispatch("submit", {}) == "Submitted"
    saved = a.ws.active
    a.select()
    assert a.ws.active == saved and a.checks.runs == 2
    assert any(e == "issue_match" for e, _ in events)


def test_repeat_shortening_never_replaces_a_new_candidate(tmp_path):
    a, events = make(tmp_path)
    def send():
        a.step({"role": "assistant", "tool_calls": [
            {"id": "call", "function": {"name": "check", "arguments": json.dumps(ARGS)}}]})
        return json.loads(a.messages[-1]["content"])
    assert send()["classification"] == "REPRODUCED"
    assert "Same patch" in send()["note"]
    assert a.checks.runs == 1
    edit(a)
    after = send()
    assert after["classification"] == "FIXED" and after["candidate"]["status"] == "pass"
    assert after["original"]["cached"] and a.checks.runs == 2
    assert len([e for e, _ in events if e == "repeat_check"]) == 1
    assert "Traceback" in [r["output"] for e, r in events if e == "tool"][-1]


def test_new_patch_gets_full_failure_even_at_same_location(tmp_path):
    a, _ = make(tmp_path, FAIL)
    edit(a)
    assert "Traceback" in a.dispatch("check", ARGS)["candidate"]["output"]
    a.dispatch("edit", {"path": "pkg.py", "old": "iter('a')", "new": "iter('b')"})
    assert "Traceback" in a.dispatch("check", ARGS)["candidate"]["output"]
    assert a.checks.runs == 3
