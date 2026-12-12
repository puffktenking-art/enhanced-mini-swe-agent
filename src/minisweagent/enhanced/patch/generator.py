import difflib
from dataclasses import asdict

from minisweagent.exceptions import FormatError, LimitsExceeded

from ..adapters import Budget, MeteredModel
from ..contracts import Diagnosis, IssueContext, PatchCandidate, PatchPlan, RepoContext, TestResult
from ..diagnosis.feedback import diagnose
from ..diagnosis.root_cause import changed_regions, links, model_inference
from ..versioning.manager import VersionManager
from .planner import PatchConfig, messages
from .validator import PatchError


class ExploreRequest(Exception):
    """Hand off the already paid first command to the isolated exploration loop."""


def unified(path: str, old: str, new: str) -> str:
    lines = difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                 "a/" + path, "b/" + path)
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)


def parse_plan(obj: dict) -> PatchPlan:
    if not isinstance(obj, dict):
        raise PatchError("Expected a repair plan")
    symbols, steps = obj.get("target_symbols"), obj.get("steps")
    if not isinstance(symbols, list) or not all(isinstance(symbol, str) for symbol in symbols):
        raise PatchError("Invalid plan field: target_symbols")
    if not isinstance(steps, list) or not steps:
        raise PatchError("Invalid plan field: steps")
    steps = [item.get("step") if isinstance(item, dict) else item for item in steps]
    if not all(isinstance(step, str) and step.strip() for step in steps):
        raise PatchError("Invalid plan field: steps")
    if any(not isinstance(obj.get(k), str) or not obj[k].strip() for k in ("expected_effect", "risk")):
        raise PatchError("A plan requires steps, expected effect and risk")
    return PatchPlan(symbols, steps, obj["expected_effect"], obj["risk"])


class PatchService:
    """C's entry point for the shared orchestrator. A tests manager.cwd and B selects snapshots."""

    def __init__(self, manager: VersionManager, model, config: PatchConfig | None = None):
        self.versions = manager
        self.events = manager.events
        self.model = MeteredModel(model, self.events)
        self.config = config or PatchConfig()

    def observe(self, result: TestResult, context: RepoContext, diff: str, history: list[PatchCandidate],
                budget: Budget | None = None) -> Diagnosis | TestResult:
        if self.config.structured_diagnosis:
            diag = diagnose(result, context, diff, history, events=self.events)
            if (self.config.model_hypothesis and context.revision == result.revision
                    and diag.error_type not in {"Passed", "EnvironmentError", "Timeout"}):
                if budget is None:
                    raise ValueError("Model-assisted diagnosis requires the shared task budget")
                try:
                    accepted = model_inference(diag, context, diff, self.model, budget)
                except (ValueError, FormatError, LimitsExceeded) as exc:
                    self.events.record("hypothesis_fallback", reason=type(exc).__name__)
                else:
                    self.events.record("model_hypothesis", accepted=accepted, hypothesis=diag.hypothesis,
                                       revision=diag.revision, suggestion=diag.suggestion)
            return diag
        raw_ref = self.events.retain(result.raw_log(), ".log")
        self.events.record("raw_feedback", revision=result.revision, raw_log_ref=raw_ref, returncode=result.returncode)
        return result

    def _edit_diff(self, edits: list[dict], context: RepoContext, symbols: tuple[str, ...] = ()) -> str:
        if not isinstance(edits, list):
            raise PatchError("Expected a list of exact-text edits")
        paths = {s.path for s in context.snippets}
        originals, updated = {}, {}
        for edit in edits:
            if not isinstance(edit, dict) or not all(isinstance(edit.get(k), str) for k in ("path", "old", "new")):
                raise PatchError("Invalid exact-text edit")
            path, old, new = edit["path"], edit["old"], edit["new"]
            if path not in paths:
                raise PatchError(f"Edit path was not retrieved: {path}", kind="missing_path", path=path, symbols=symbols)
            if path not in originals:
                originals[path] = updated[path] = self.versions.read(context.revision, path)
            if not old or updated[path].count(old) != 1:
                raise PatchError(f"Edit must match one occurrence in {path}", kind="text_mismatch", path=path, symbols=symbols)
            updated[path] = updated[path].replace(old, new, 1)
        return "".join(unified(path, text, updated[path]) for path, text in originals.items())

    def propose(self, issue: IssueContext, context: RepoContext, diagnosis: Diagnosis | TestResult | None,
                history: list[PatchCandidate], budget: Budget) -> PatchCandidate:
        if context.revision != self.versions.current().revision:
            raise PatchError("Refresh repository context before generating a candidate")
        if not self.config.structured_diagnosis and isinstance(diagnosis, Diagnosis):
            raise PatchError("Raw-log mode expects the original TestResult")
        try:
            obj = self.model.complete(messages(issue, context, diagnosis, history, self.config), budget, "patch")
            if self.config.allow_exploration and obj.get("action") == "explore":
                command = obj.get("command")
                if not isinstance(command, str) or not command.strip():
                    raise PatchError("Exploration requires a nonempty command")
                raise ExploreRequest(command)
            plan = parse_plan(obj.get("plan")) if self.config.patch_plan else None
            targets = tuple(plan.target_symbols) if plan else ()
            diff = obj["diff"] if "diff" in obj else self._edit_diff(obj.get("edits"), context, targets)
            if not isinstance(diff, str) or not isinstance(obj.get("reason"), str) or not obj["reason"].strip():
                raise PatchError("Expected a patch and a reason")
            if not diff:
                raise PatchError("Candidate makes no change", kind="no_change", symbols=targets)
            self.events.retain(diff, ".patch")
            symbols = [s.symbol for s in context.snippets if any(links(s, *r) for r in changed_regions(diff))]
            candidate = PatchCandidate.create(context.revision, diff, reason=obj["reason"], symbols=symbols, plan=plan)
            self.versions.validate(candidate)
        except ExploreRequest:
            raise
        except Exception as exc:
            self.events.record("proposal_error", revision=context.revision, kind=type(exc).__name__, error=str(exc))
            raise
        self.events.record("proposal", **{k: v for k, v in asdict(candidate).items() if k != "diff"},
                           diff_ref=self.events.retain(diff, ".patch"))
        return candidate

    def refine(self, issue: IssueContext, context: RepoContext, previous_patch: PatchCandidate,
               diagnosis: Diagnosis | TestResult, budget: Budget, *, history=()) -> PatchCandidate:
        return self.propose(issue, context, diagnosis, [*history, previous_patch], budget)

    def propose_many(self, issue, context, diagnosis, history, budget, count: int = 1) -> list[PatchCandidate]:
        if not 1 <= count <= self.config.max_candidates or (not history and count != 1):
            raise ValueError("Generate one first candidate and bound later alternatives by max_candidates")
        candidates = []
        for _ in range(count):
            try:
                candidate = self.propose(issue, context, diagnosis, [*history, *candidates], budget)
            except LimitsExceeded:
                if candidates:
                    break
                raise
            if candidate.candidate_id not in {c.candidate_id for c in candidates}:
                candidates.append(candidate)
        return candidates
