"""C's bindings for B's controller and A's visible-test executor."""

from dataclasses import dataclass

from .adapters import Budget
from .contracts import Diagnosis, IssueContext, PatchCandidate, RepoContext, RestoreResult, SnapshotRef, Snippet, TestResult
from .patch.generator import PatchService
from .patch.recovery import repair_rejected
from .patch.validator import PatchError


@dataclass
class PatchStages:
    service: PatchService
    budget: Budget

    def patch(self, issue: IssueContext, context: RepoContext, feedback: Diagnosis | TestResult | None,
              history: list[PatchCandidate]) -> tuple[PatchCandidate, SnapshotRef]:
        candidate = self.service.propose(issue, context, feedback, history, self.budget)
        return candidate, self.service.versions.apply(candidate)

    def diagnose(self, result: TestResult, context: RepoContext, diff: str, history: list[PatchCandidate]):
        return self.service.observe(result, context, diff, history, self.budget)

    def retry_rejected(self, issue: IssueContext, context: RepoContext, target: Snippet,
                       feedback: Diagnosis | TestResult, rejection: str) -> tuple[PatchCandidate, SnapshotRef]:
        if not self.service.config.structured_diagnosis and isinstance(feedback, Diagnosis):
            raise PatchError("Raw-log mode expects the original TestResult")
        first_line = target.text.partition("\n")[0]
        if not first_line.strip():
            raise PatchError("The selected span must start at the definition or its decorator")
        candidate = repair_rejected(self.service, issue, context, target, feedback, rejection, self.budget)
        if not self.service.config.patch_plan:
            candidate.plan, candidate.risk = None, "unknown"
        return candidate, self.service.versions.apply(candidate)

    def rollback(self, target_snapshot: str) -> RestoreResult:
        return self.service.versions.restore(target_snapshot)

    def finalize(self, target_snapshot: str) -> str:
        manager = self.service.versions
        diff = manager.export(manager.base_revision, target_snapshot)
        self.service.events.record("export", base_revision=manager.base_revision, snapshot_id=target_snapshot,
                                   diff_ref=self.service.events.retain(diff, ".patch"))
        return diff
