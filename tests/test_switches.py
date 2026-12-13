import time

from a7lite.agent import Agent
from a7lite.evidence import select_frontier
from a7lite.features import GROUPS, resolve
from a7lite.verification import Checks, verdict
from a7lite.workspace import Workspace, digest


def ignore(*args, **kwargs):
    pass


class Stub:
    calls = 0


def test_b_without_c_can_follow_new_stack_frame(tmp_path):
    files = {"a.py": "def entry():\n    return -1\n", "b.py": "def newplace():\n    return 0\n"}
    task = {"problem_statement": "entry() is incorrect", "repo": "example"}
    cfg = dict(seconds=90, max_steps=8, max_checks=6)
    def runner(*args):
        return {"status": "fail", "output": 'File "/testbed/b.py", line 2, in newplace\nValueError: broken'}
    for disabled in ("", "followup"):
        agent = Agent(task, files, cfg, "full", Stub(), tmp_path, ignore, runner, variant="b", disable=disabled)
        agent.dispatch("edit", dict(path="a.py", old="-1", new="1"))
        arg = dict(role="issue", kind="probe", body="assert x")
        result = agent.dispatch("check", arg)
        assert "diagnosis" not in result
        if not disabled:
            assert result["followup_locations"] == ["b.py:1-2 newplace"]
        else:
            assert "followup_locations" not in result
        assert "followup_locations" not in agent.dispatch("check", arg)


def test_plain_is_b_minus_only_navigation():
    assert resolve("plain", "full") == resolve("b", "full", disable="b42") == frozenset()
    for group, children in GROUPS.items():
        assert resolve("full", "full") - resolve("full", "full", disable=group) == set(children)


def test_protect_pass_sets_even_if_new_candidate_has_more_passes():
    w = Workspace({"file.py": "x=0\n"})
    checks = Checks({}, 10, time.monotonic()+50, ignore)
    for key in "abc":
        checks.specs["probe", key] = "issue"
        checks.cache[digest(""), "probe", key] = {"status":"fail"}
    for new, passed in (("1","a"), ("2","bc")):
        w.edit("file.py", "x="+str(int(new)-1), "x="+new)
        for key in "abc":
            checks.cache[digest(w.diff()), "probe", key] = {"status":"pass" if key in passed else "fail"}
    assert select_frontier(w, checks, verdict, True)[0] == "v1"


def test_coverage_is_independent_of_review(tmp_path):
    source = {"pkg.py": "def get(obj):\n    return obj.option\n"}
    def runner(task, patch, kind, body, timeout):
        return {"status": "pass" if patch or kind == "pytest" else "fail"}
    for disabled in ("", "coverage"):
        agent = Agent({"repo":"pkg","problem_statement":"get() fails"}, source,
                      dict(seconds=120,max_steps=20,max_checks=8), "full", Stub(), tmp_path, ignore,
                      runner, variant="abc", disable=disabled)
        agent.dispatch("edit", dict(path="pkg.py", old="obj.option", new="getattr(obj, 'option', None)"))
        agent.dispatch("check", dict(role="issue", kind="probe", body="import pkg\nassert pkg.get(None) is None"))
        agent.dispatch("check", dict(role="control", kind="pytest", body="tests/test_pkg.py"))
        if not disabled:
            assert "coverage_gap" in agent.dispatch("submit", {})
            assert agent.status() == "UNKNOWN"
        else:
            assert agent.status() == "VERIFIED"
        assert agent.dispatch("submit", {}) == "Submitted"
