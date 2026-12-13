import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from minisweagent.enhanced.adapters import Budget
from minisweagent.enhanced.contracts import IssueContext, PatchCandidate, RepoContext, Snippet, TestResult
from minisweagent.enhanced.events import EventLog
from minisweagent.enhanced.orchestrator import PatchStages
from minisweagent.enhanced.patch.generator import PatchService, parse_plan
from minisweagent.enhanced.patch.planner import PatchConfig, retrieval_feedback
from minisweagent.enhanced.patch.recovery import verified_span
from minisweagent.enhanced.patch.validator import PatchError, git
from minisweagent.enhanced.versioning.manager import VersionManager
from minisweagent.exceptions import FormatError, LimitsExceeded


class ScriptedModel:
    config = SimpleNamespace(model_name="fixture")

    def __init__(self, *answers):
        self.answers = iter(answers)
        self.requests = []

    def format_message(self, **message):
        return message

    def query(self, messages):
        self.requests.append(messages)
        answer = next(self.answers)
        if isinstance(answer, Exception):
            raise answer
        return {"extra": {"cost": 0.25, "response": {"usage": {"prompt_tokens": 30, "completion_tokens": 10}},
                          "actions": [{"command": json.dumps(answer)}]}}


def edit(new, old="return 0"):
    return {"edits": [{"path": "calc.py", "old": old, "new": new}], "reason": "preserve valid inputs",
            "plan": {"target_symbols": ["calc"], "steps": ["update the return expression"],
                     "expected_effect": "retain the input", "risk": "check None"}}


def test_plan_steps_normalize_recorded_formats_without_guessing_missing_instructions():
    plan = edit("return x")["plan"]
    steps = ["check edge cases", {"step": "edit the return value", "expected_effect": "retain input"}]
    assert parse_plan({**plan, "steps": steps}).steps == ["check edge cases", "edit the return value"]
    for invalid in ([], "edit", [{"description": "edit"}], [{"step": None}], ["   "], [3]):
        with pytest.raises(PatchError, match="steps"):
            parse_plan({**plan, "steps": invalid})


def test_recovery_requires_the_whole_definition_even_if_the_prefix_parses():
    source = "class Calc:\r\n    def first(self): return 1\r\n    def last(self): return 2\r\n"
    clipped = Snippet("calc.py", "Calc", 1, 2, "class Calc:\n    def first(self): return 1")
    with pytest.raises(PatchError, match="complete Python definition"):
        verified_span(source, clipped)
    method = Snippet("calc.py", "Calc.last", 3, 3, "    def last(self): return 2")
    assert verified_span(source, method) == "    def last(self): return 2\r\n"


@pytest.fixture
def module(tmp_path):
    repo = tmp_path / "original"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "calc.py").write_bytes(b"def calc(x):\n    return 0\n")
    git(repo, "add", ".")
    git(repo, "-c", "user.name=test", "-c", "user.email=t@localhost", "commit", "-qm", "base")
    return VersionManager(str(repo), events=EventLog(tmp_path / "trace"), parent=str(tmp_path))


def ctx(dev, text=None):
    rev = dev.current().revision
    return RepoContext(rev, [Snippet("calc.py", "calc", 1, 2, text or dev.read(rev, "calc.py"))])


def test_switches_failure_history_and_alternatives(module):
    config_file = Path(__file__).parents[2] / "src/minisweagent/config/enhanced/patch.yaml"
    config = PatchConfig(**yaml.safe_load(config_file.read_text()))
    model = ScriptedModel(edit("return x or 0"), edit("return x", "return x or 0"), edit("return x if x is not None else None", "return x or 0"))
    service = PatchService(module, model, config)
    issue = IssueContext("Preserve None and numeric inputs")
    budget = Budget(3)
    p1 = service.propose(issue, ctx(module), None, [], budget)
    s1 = module.apply(p1)
    node = "t.py::test_none"
    obs = TestResult(s1.revision, {node: "FAIL"}, {node: "PASS"}, f"calc.py:2: in calc\nE   assert 0 is None\nFAILED {node}", returncode=1)
    diag = service.observe(obs, ctx(module), p1.diff, [])
    assert retrieval_feedback(diag)["symbols"] == ["calc"]
    alts = service.propose_many(issue, ctx(module), diag, [p1], budget, 2)
    assert len(alts) == 2 and all(p.base_revision == s1.revision for p in alts)
    assert all(p.changed_symbols == ["calc"] and p.plan.steps for p in alts)
    assert p1.candidate_id in model.requests[1][1]["content"] and "Regression" in model.requests[1][1]["content"]
    v2 = module.apply(alts[0])
    module.restore(s1.snapshot_id)
    assert module.apply(alts[1]).diff_hash != v2.diff_hash and module.current().revision != v2.revision
    with pytest.raises(LimitsExceeded):
        service.propose(issue, ctx(module), diag, alts, budget)
    assert len(model.requests) == budget.calls == 3 and budget.cost == 0.75


def test_raw_and_plan_ablation_keep_validation_and_meter_failures(module):
    model = ScriptedModel(edit("return x"), edit("return ("), FormatError({"extra": {"cost": 0.375}}))
    service = PatchService(module, model, PatchConfig(patch_plan=False, structured_diagnosis=False))
    context = ctx(module)
    obs = TestResult(context.revision, stdout="raw evidence only", returncode=1)
    assert service.observe(obs, context, "", []) is obs
    issue, budget = IssueContext("Return x"), Budget(4, max_cost=0.7)
    candidate = service.propose(issue, context, obs, [], budget)
    assert candidate.plan is None
    system, user = model.requests[0]
    assert '"plan"' not in system["content"] and json.loads(user["content"])["test_feedback"] == obs.stdout
    with pytest.raises(PatchError, match="SyntaxError"):
        service.propose(issue, context, obs, [], budget)
    with pytest.raises(FormatError):
        service.propose(issue, context, obs, [], budget)
    with pytest.raises(LimitsExceeded):
        service.propose(issue, context, obs, [], budget)
    events = [json.loads(line) for line in (module.events.directory / "events.jsonl").read_text().splitlines()]
    calls = [r for r in events if r["event"] == "model_call"]
    assert len(calls) == 3 and calls[-1]["over_cost_limit"] and calls[-1]["outcome"] == "failed"
    assert module.current().revision == module.base_revision and calls[0]["input_tokens"] == 30


@pytest.mark.parametrize(("path", "accepted"), [("calc.py", True), ("unseen.py", False)])
def test_model_hypotheses_need_a_citation_and_count_against_budget(module, path, accepted):
    context = ctx(module)
    model = ScriptedModel({"hypothesis": "constant return", "suggestion": "inspect calc", "path": path, "line": 2})
    service = PatchService(module, model, PatchConfig(model_hypothesis=True))
    obs = TestResult(context.revision, stdout="calc.py:2: in calc\nE   assert 0 is None\nFAILED t.py::test_none", returncode=1)
    budget = Budget(1)
    diag = service.observe(obs, context, "", [], budget)
    assert ("model hypothesis" in diag.hypothesis) == accepted and budget.calls == 1


def test_recover_rejected_edit_uses_current_lines_and_shared_budget(module):
    model = ScriptedModel(edit("return 99", "stale old text"),
                          {"replacement": "def calc(x):\n    return x", "reason": "preserve x"})
    hooks = PatchStages(PatchService(module, model), Budget(2))
    context = ctx(module)
    issue = IssueContext("Preserve the input")
    feedback = TestResult(context.revision, stdout="assert 0 == 9", returncode=1)
    with pytest.raises(PatchError, match="match one occurrence") as exc:
        hooks.patch(issue, context, feedback, [])
    candidate, snap = hooks.retry_rejected(issue, context, context.snippets[0], feedback, str(exc.value))
    assert PatchCandidate.from_dict(json.loads(json.dumps(asdict(candidate)))) == candidate
    assert module.read(snap.revision, "calc.py") == "def calc(x):\n    return x\n" and hooks.budget.calls == 2
    assert json.loads(model.requests[-1][1]["content"])["current_definition"].endswith("return 0\n")
    with pytest.raises(PatchError, match="stale"):
        hooks.retry_rejected(issue, context, context.snippets[0], feedback, str(exc.value))


@pytest.mark.parametrize(("replacement", "error"), [
    ("def calc(other):\n    return other", "signature"),
    ("def calc(x):\n    return x\n\ndef second(): pass", "one Python definition"),
])
def test_recovery_enforces_selected_scope(module, replacement, error):
    context = ctx(module)
    feedback = TestResult(context.revision, stdout="assert False", returncode=1)
    model = ScriptedModel({"replacement": replacement, "reason": "fixture"})
    hooks = PatchStages(PatchService(module, model), Budget(1))
    with pytest.raises(PatchError, match=error):
        hooks.retry_rejected(IssueContext("preserve x"), context, context.snippets[0], feedback, "invalid patch")
    assert module.current().revision == module.base_revision and hooks.budget.calls == 1


def test_recovery_respects_plan_and_diagnosis_switches(module):
    context = ctx(module)
    raw = TestResult(context.revision, stdout="FAILED t.py::t - AssertionError: expected input", returncode=1)
    model = ScriptedModel({"replacement": "def calc(x):\n    return x", "reason": "preserve x"})
    structured = PatchService(module, model).observe(raw, context, "", [])
    hooks = PatchStages(PatchService(module, model, PatchConfig(patch_plan=False, structured_diagnosis=False)), Budget(1))
    with pytest.raises(PatchError, match="Raw-log mode"):
        hooks.retry_rejected(IssueContext("preserve input"), context, context.snippets[0], structured, "rejected")
    candidate, _ = hooks.retry_rejected(IssueContext("preserve input"), context, context.snippets[0], raw, "rejected")
    assert candidate.plan is None and candidate.risk == "unknown" and hooks.budget.calls == 1
