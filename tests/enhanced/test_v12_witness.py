# ruff: noqa: PT006 -- parameter names follow AGENTS.md.
"""Exercise real local action dispatch and synthetic, authenticated paired evidence."""

from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path

import pytest

from experiments.v10.score import encode
from experiments.v12.evaluate import audit_decision, verdict
from experiments.v12.paired import MAX_PAIRS, PairedProbes, observed, packages_for, verified_trials
from minisweagent.enhanced.v12.witness import WitnessAgent, classify, meaningful, route
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output

SCRIPT = "from sample.tools import double\nassert double(4) == 8\n"
PATCH = """diff --git a/src/sample/tools.py b/src/sample/tools.py
--- a/src/sample/tools.py
+++ b/src/sample/tools.py
@@ -1 +1 @@
-result = 1
+result = 2
"""
ISSUE = {"name": "example", "kind": "issue", "base": "failed", "draft": "failed", "revision": "passed"}
CONTROL = {"name": "control", "kind": "control", "base": "passed", "draft": "failed", "revision": "passed"}


def test_local_loop_dispatches_pair_and_preserves_other_actions(tmp_path: Path):
    env = LocalEnvironment(cwd=str(tmp_path))
    actions = [
        {"command": "echo local-start"},
        {"command": "  PAIR  \n" + SCRIPT},
        {"command": "echo PAIR is ordinary output"},
        {"command": "echo from-shell > witness.txt"},
    ]
    model = DeterministicModel(
        outputs=[
            make_output("inspect", actions, cost=0.0),
            make_output("finish", [{"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"}], cost=0.0),
        ],
        cost_per_call=0,
    )

    def describe(script: str) -> str:
        return sha256(script.encode()).hexdigest() if meaningful(script, {"sample"}) else "invalid"

    agent = WitnessAgent(
        model, env, check=describe, system_template="Offline", instance_template="{{task}}", step_limit=2
    )
    result = agent.run("Local dispatch")
    assert result["exit_status"] == "Submitted" and not result["submission"]
    assert model.current_index == 1 and agent.n_calls == 2
    assert (tmp_path / "witness.txt").read_text().strip() == "from-shell"
    text = "\n".join(m["content"] for m in agent.messages[3:] if m["role"] == "user")
    fingerprint = sha256(SCRIPT.encode()).hexdigest()
    assert text.index("local-start") < text.index(fingerprint) < text.index("PAIR is ordinary output")
    assert text.count(fingerprint) == 1


def test_real_pair_unavailable_package_and_limit_stay_local(tmp_path: Path):
    env = LocalEnvironment(cwd=str(tmp_path))
    with ExitStack() as stack:
        pairs = PairedProbes({}, "", env, "", tmp_path, stack)
        model = DeterministicModel(
            outputs=[
                make_output("try", [{"command": "PAIR\n" + SCRIPT}] * (MAX_PAIRS + 1), cost=0.0),
                make_output("stop", [{"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"}], cost=0.0),
            ],
            cost_per_call=0,
        )
        agent = WitnessAgent(model, env, check=pairs, system_template="Local", instance_template="Try", step_limit=2)
        assert agent.run()["exit_status"] == "Submitted"
        text = "\n".join(m["content"] for m in agent.messages[3:] if m["role"] == "user")
        assert text.count("Unavailable package") == MAX_PAIRS
        assert text.count("PAIR limit reached") == 1
        assert pairs.calls == MAX_PAIRS + 1 and not pairs.trials
        assert pairs.base is pairs.draft is None and not list(tmp_path.iterdir())


def test_route_prioritizes_verified_replacements_and_concrete_losses():
    visible = {"base": {"one": "passed"}, "draft": {"one": "failed"}}
    recovered = [ISSUE | {"draft": "passed"}]
    assert route(visible, recovered, supported=False, alternative=True) == "verified_alternative"
    assert route(visible, recovered, supported=False, alternative=False) == "regression"
    for outcome in ("passed", "skipped", "error"):
        stable = {"base": visible["base"], "draft": {"one": outcome}}
        assert route(stable, recovered, supported=False, alternative=False) == "unsupported"
        assert route(stable, recovered, supported=True, alternative=False) == "prior_improvement"
        prior_error = [ISSUE | {"base": "probe_error", "draft": "passed"}]
        assert route(stable, prior_error, supported=True, alternative=False) == "prior_improvement"
        assert route(stable, [CONTROL | {"draft": "passed"}], supported=True, alternative=False) == "inconclusive"
    failed = {"base": {"one": "failed"}, "draft": {"one": "failed"}}
    assert route(failed, [ISSUE], supported=True, alternative=False) == "inconclusive"


def test_script_filters_require_project_import_call_and_nonconstant_assert():
    assert packages_for(PATCH) == {"sample"}
    assert packages_for(PATCH.replace("src/sample/tools.py", "tests/test_tools.py")) == set()
    assert not packages_for("") and not packages_for("not a diff")
    assert meaningful(SCRIPT, {"sample"})
    assert meaningful("import sample.api as api\nassert api.answer() == 4", {"sample"})
    for script in (
        "from unrelated import double\nassert double(4) == 8",
        "import sample\nassert sample.value == 8",
        "import sample\nsample.answer()\nassert True",
        "import sample\nsample.answer()",
    ):
        assert not meaningful(script, {"sample"})
    data = {"status": "failed", "line": 2, "error": "AssertionError", "assertions": 1}
    assert observed(data | {"stdout": "log", "traceback": "not public", "script": SCRIPT}) == data


def test_classification_requires_an_observed_failure_on_the_current_version():
    for original in ("passed", "failed", "probe_error", "unknown"):
        for current in ("passed", "failed", "probe_error", "unknown"):
            expected = {("passed", "failed"): "control", ("failed", "failed"): "issue"}
            assert classify(original, current) == expected.get((original, current), "no_evidence")


def trial(root: Path, index: int, base: str = "failed", draft: str = "failed") -> dict:
    name = f"trial-{index}"
    folder = root / name
    folder.mkdir()
    content = f"# check {index}\n{SCRIPT}".encode()
    (folder / "check.py.txt").write_bytes(content)
    data = {
        "name": name,
        "kind": classify(base, draft),
        "sha256": sha256(content).hexdigest(),
        "base": base,
        "draft": draft,
    }
    (folder / "result.json").write_bytes(encode(data))
    for label in ("base", "draft"):
        (folder / label).mkdir()
        (folder / label / "probe.json").write_bytes(encode({"status": data[label]}))
    return data


def test_verified_trials_keeps_valid_evidence_and_checks_ignored_trials(tmp_path: Path):
    issue = trial(tmp_path, 1)
    skipped = trial(tmp_path, 2, "probe_error")
    control = trial(tmp_path, 4, "passed")
    assert verified_trials(tmp_path, [issue, skipped, control]) == [issue, control]
    (tmp_path / "trial-2/draft/probe.json").write_bytes(encode({"status": "passed"}))
    with pytest.raises(ValueError, match="outcome"):
        verified_trials(tmp_path, [issue, skipped, control])


@pytest.mark.parametrize(("item",), [("script",), ("result",), ("kind",), ("base",), ("draft",)])
def test_reject_changed_script_record_classification_or_side(tmp_path: Path, item: str):
    data = trial(tmp_path, 1)
    folder = tmp_path / data["name"]
    if item == "script":
        (folder / "check.py.txt").write_bytes(SCRIPT.encode())
    elif item == "result":
        (folder / "result.json").write_bytes(encode(data | {"draft": "passed"}))
    elif item == "kind":
        data["kind"] = "control"
        (folder / "result.json").write_bytes(encode(data))
    else:
        (folder / item / "probe.json").write_bytes(encode({"status": "passed"}))
    with pytest.raises(ValueError, match="Changed trial"):
        verified_trials(tmp_path, [data])


def test_reject_repeated_excessive_and_unsafe_trial_references(tmp_path: Path):
    first = trial(tmp_path, 1)
    assert verified_trials(tmp_path, []) == []
    with pytest.raises(ValueError, match="Repeated"):
        verified_trials(tmp_path, [first, first | {"name": "trial-2"}])
    with pytest.raises(ValueError, match="excessive"):
        verified_trials(tmp_path, [first | {"sha256": f"{i:064x}"} for i in range(MAX_PAIRS + 1)])
    for name in ("../trial-1", "trial-0", f"trial-{MAX_PAIRS + 1}"):
        with pytest.raises(ValueError, match="name"):
            verified_trials(tmp_path, [first | {"name": name}])


def test_previous_failures_alone_cannot_justify_new_edits():
    visible = {"normal": "passed", "old": "failed"}
    row = {"alt": {"base": visible, "current": visible}}
    assert verdict(row, visible, [ISSUE, CONTROL], []) == (False, "no_verified_gain")
    assert verdict(row, visible | {"old": "passed"}, [], []) == (False, "no_verified_gain")
    assert verdict(row, visible, [], [ISSUE | {"base": "probe_error"}]) == (False, "no_verified_gain")
    assert verdict(row, visible, [], [ISSUE]) == (True, "issue_fixed")
    assert verdict(row, visible, [], [CONTROL]) == (True, "control_fixed")


def test_repository_repair_and_fresh_issue_gain_both_protect_older_passes():
    base = {"lost": "passed", "improved": "failed"}
    current = {"lost": "failed", "improved": "passed"}
    row = {"alt": {"base": base, "current": current}}
    repaired = {"lost": "passed", "improved": "passed"}
    assert verdict(row, repaired, [], []) == (True, "visible_regression_fixed")
    assert verdict(row, {"lost": "passed"}, [], [ISSUE]) == (False, "mismatched_targets")
    for outcome in ("failed", "error", "skipped"):
        for key in ("lost", "improved"):
            assert verdict(row, repaired | {key: outcome}, [], [ISSUE]) == (False, "visible_pass_lost")
    for outcome in ("failed", "probe_error"):
        lost = ISSUE | {"draft": "passed", "revision": outcome}
        bad_control = CONTROL | {"revision": outcome}
        assert verdict(row, repaired, [lost], []) == (False, "draft_probe_lost")
        assert verdict(row, repaired, [bad_control], []) == (False, "control_lost")
        stable = {"alt": {"base": repaired, "current": repaired}}
        assert verdict(stable, repaired, [lost], [ISSUE]) == (False, "draft_probe_lost")
        assert verdict(stable, repaired, [bad_control], [ISSUE]) == (False, "control_lost")


def test_audit_rebuilds_decision_from_synthetic_side_records(tmp_path: Path):
    paired = trial(tmp_path, 1)
    previous = CONTROL | {"draft": "passed"}
    visible = {"normal": "passed"}
    row = {
        "alt": {"base": visible, "current": visible, "current_tree": "1" * 40},
        "evidence": {"probes": [{k: v for k, v in previous.items() if k != "revision"}]},
    }
    (tmp_path / "proposal.patch").write_bytes(PATCH.encode())
    (tmp_path / "new-visible").mkdir()
    (tmp_path / "new-visible/repository.json").write_bytes(encode({"tests": visible}))
    control = tmp_path / "new-checks/control"
    revision = tmp_path / "trial-1/revision"
    for folder in (control, revision):
        folder.mkdir(parents=True)
        (folder / "probe.json").write_bytes(encode({"status": "passed"}))
    report = {
        "proposal_sha256": sha256(PATCH.encode()).hexdigest(),
        "tree": "2" * 40,
        "visible": visible,
        "previous": [previous],
        "new": [paired | {"revision": "passed"}],
        "accept": True,
        "reason": "issue_fixed",
    }
    (tmp_path / "measurement.json").write_bytes(encode(report))
    assert audit_decision(row, tmp_path, [paired]) == (True, "issue_fixed")
    (control / "probe.json").write_bytes(encode({"status": "probe_error"}))
    with pytest.raises(ValueError, match="disagrees"):
        audit_decision(row, tmp_path, [paired])
    (tmp_path / "proposal.patch").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Inconsistent revision"):
        audit_decision(row, tmp_path, [paired])
