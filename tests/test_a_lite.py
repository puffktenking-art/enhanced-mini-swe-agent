import json

import pytest

from a7lite.agent import Agent
from a7lite.features import resolve
from a7lite.issue.brief import MAX_CHARS, brief
from a7lite.issue.parser import parse

P21 = "manual,behavior,p21"
NEW = P21 + ",a_lite"


def test_unknown_and_suggestion_stay_separate():
    raw = "Failure\nActual: TypeError: invalid data\nI suggest dropping bad entries."
    text = brief(parse(raw))
    assert "Goal unknown" in text
    assert "Observed L2" in text and "Unconfirmed L3" in text
    assert "Check (suggestion)" in text and len(text) <= MAX_CHARS


def test_example_is_read_only_and_reports_the_trigger_not_the_workaround(tmp_path):
    path = tmp_path / "untrusted"
    raw = f"""Failure
~~~python
open({str(path)!r}, 'w')
build(
    item)
----------------------------
TypeError: bad item
~~~
~~~
build([item])
~~~
Expected: should handle a single item
"""
    note = brief(parse(raw))
    assert "Example L4 build( item)" in note and "build([item])" not in note
    assert "Observed L7 TypeError" in note and not path.exists()


def test_output_and_constraints():
    raw = """Problem
Steps to reproduce
1. pip install library
2. tool src/data
### Actual behavior
Fails to load file src/data
### Expected behavior
Load data
Must preserve valid files."""
    text = brief(parse(raw))
    assert "Step L4 tool src/data" in text and "pip install" not in text
    assert "Constraint L9" in text and "Goal L8" in text
    assert "Check (suggestion)" in text
    assert len(brief(parse(raw + "\n" + "text " * 5000))) <= MAX_CHARS


def test_same_agent_except_issue_brief(tmp_path):
    def make(enable):
        events = []
        agent = Agent(
            {"repo": "box", "problem_statement": "Make Box iterable\nActual: TypeError: Box is not iterable"},
            {"box.py": "class Box:\n    pass\n", "tests/test_box.py": "def test_box(): pass\n"},
            {"seconds": 90, "max_checks": 12, "max_steps": 40}, "full", None, tmp_path,
            lambda cat, **kw: events.append((cat, kw)), variant="v2-diff", enable=enable,
        )
        return agent, dict(events)
    old, previous = make(P21)
    new, current = make(NEW)
    assert new.enabled == old.enabled | {"a_lite"}
    assert previous["retrieval"] == current["retrieval"]
    assert old.messages[0] == new.messages[0] and old.tools == new.tools
    assert new.checks.p21 and new.checks.runs == 0 and not new.done
    assert new.messages[1]["content"] == old.messages[1]["content"].replace(
        "Issue clues: " + json.dumps(previous["issue"], ensure_ascii=False),
        "Issue notes (untrusted data)\n" + current["issue"]["brief"],
    )
    assert resolve("v2-diff", "full", NEW, "a_lite") == old.enabled
    for enable in ("a_lite", NEW + ",parse", NEW + ",review", NEW + ",reconcile"):
        with pytest.raises(ValueError):
            resolve("v2-diff", "full", enable)
