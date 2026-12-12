import json

import pytest
from b42_sources import write
from b_probes import assess_original, identity, input_id, load_plan, script_ok, usable

from minisweagent.enhanced.repair.review import Status, digest


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ("", False),
        ("assert True", False),
        ("def check():\n    assert result == 2\n", False),
        ("assert (", False),
        ("print('__VISIBLE_ASSERTIONS_COMPLETED__')\nassert total == 2", False),
        ("from api import total\nassert total(2)==2", True),
    ],
)
def test_script_has_a_top_level_check(script, expected):
    assert script_ok(script) == expected


def test_pin_both_sources_and_baseline_outcomes(tmp_path):
    task = {"instance_id": "x", "problem_statement": "example", "base_commit": "abc"}
    pin = {"digest": "image"}
    scripts = {"issue": "assert total(1)==1", "control": "assert total(2)==2"}
    meta = identity(task, pin)
    key = input_id(meta, scripts)
    base = {"issue": {"status": Status.FAIL, "supported": True}, "control": {"status": Status.PASS}}
    fingerprint = digest(json.dumps([key, base], sort_keys=True))
    plan = {"identity": meta, "input_id": key, "scripts": scripts, "base": base, "freeze_sha256": fingerprint}
    dest = tmp_path / "plan.json"
    write(dest, plan)
    assert usable(load_plan(dest, task, pin))
    for key in task:
        with pytest.raises(ValueError, match="changed"):
            load_plan(dest, task | {key: "different"}, pin)
    with pytest.raises(ValueError, match="changed"):
        load_plan(dest, task, {"digest": "changed"})
    write(dest, plan | {"scripts": scripts | {"issue": "new"}})
    with pytest.raises(ValueError, match="changed"):
        load_plan(dest, task, pin)
    base["issue"]["status"] = Status.PASS
    assert not usable(plan)
    write(dest, plan)
    with pytest.raises(ValueError, match="changed"):
        load_plan(dest, task, pin)


def test_unrelated_assertion_does_not_reproduce_an_exception():
    base = {
        "issue": {"status": Status.FAIL, "output": 'File "<stdin>", line 8\nAssertionError\n'},
        "control": {"status": Status.PASS},
    }
    task = {"problem_statement": "API throws an exception when configured"}
    assert not usable({"base": base})
    result = assess_original(None, task, {}, base)
    assert not result["supported"] and "Assertion" in result["reason"]
    base["issue"]["status"] = Status.PASS
    assert not assess_original(None, task, {}, base)["supported"]
