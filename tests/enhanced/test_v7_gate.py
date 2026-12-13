import pytest

from experiments.v7.gate import accept, clean_controls, failures, optional_probe


def test_optional_outage_preserves_repository_correction():
    def unavailable() -> str:
        raise ConnectionError("private provider response")

    result = optional_probe(unavailable)
    assert result == {"status": "probe_error", "error": "ConnectionError"}
    base = {"public:issue": result["status"], "existing": "passed", "stable": "passed"}
    draft = base | {"existing": "failed"}
    assert clean_controls(base) and not clean_controls(draft)
    assert not clean_controls({"public:issue": "probe_error"})
    assert clean_controls(base | {"public:issue": "passed"})
    assert failures(base, draft) == ["existing"]
    assert accept(base, draft, base)
    assert not accept(base, draft, draft)
    assert not accept(base, draft, {"existing": "passed", "public:issue": "probe_error"})
    assert not accept(base, draft, base | {"stable": "failed"})


def test_public_reproduction_and_lost_evidence():
    assert optional_probe(lambda: "timeout")["status"] == "probe_error"
    base = {"public:issue": optional_probe(lambda: "failed")["status"], "existing": "passed"}
    fixed = base | {"public:issue": optional_probe(lambda: "passed")["status"]}
    assert failures(base, base) == ["public:issue"]
    assert accept(base, base, fixed)
    assert not accept(base, base, {"existing": "passed"})
    assert not accept(base, base, base | {"public:issue": "probe_error"})
    assert not accept(fixed, fixed, fixed)
    assert not accept({"public:x": "failed"}, {"public:x": "failed"}, {"public:x": "passed"})


@pytest.mark.parametrize(
    ("name", "status"),
    [("extra", "passed"), ("stable", "skipped"), ("stable", "timeout"), ("public:ok", "probe_error")],
)
def test_reject_changed_plan_or_lost_passing_checks(name, status):
    base = {"existing": "passed", "stable": "passed", "public:ok": "passed"}
    draft = base | {"existing": "failed"}
    assert not accept(base, draft, base | {name: status})


def test_unconfirmed_failures_do_not_trigger_or_validate():
    base = {"existing": "failed", "public:issue": "probe_error"}
    draft = {"existing": "failed", "public:issue": "failed"}
    assert failures(base, draft) == []
    assert not accept(base, draft, {"existing": "passed", "public:issue": "passed"})
    assert not accept({"existing": "timeout"}, draft, {"existing": "passed", "public:issue": "passed"})
