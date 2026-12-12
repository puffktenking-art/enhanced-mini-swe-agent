"""B4.2 context and C-native patch lifecycle, without A or B4.6."""

import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from .contracts import Diagnosis, PatchCandidate, RepoContext, TestResult
from .orchestrator import PatchStages
from .patch.mini_agent import MemberCAgent
from .repository.c_context import build_c_context, render_c_context
from .repository.retrieval import RepoContext as RankedContext
from .repository.retrieval import RepositoryIndex
from .repository.v3 import retrieve_v3
from .repository.v4.navigation import LIGHT, PREFIX, render_navigation


def prepare_b42(root: Path, revision: str, issue: str, variant: str) -> dict:
    git = ["git", "--no-optional-locks", "-C", str(root)]
    if subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip() != revision or subprocess.check_output(
        [*git, "status", "--porcelain"]
    ):
        raise ValueError("B requires a clean checkout matching the task base_commit")
    ranked = retrieve_v3(RepositoryIndex.create(root, revision), issue, "V1" if variant == LIGHT else variant)
    return package_b42(ranked, root, variant)


def package_b42(ranked: RankedContext, root: Path, variant: str) -> dict:
    if variant == LIGHT:
        return {
            "variant": LIGHT,
            "context": asdict(ranked),
            "c_context": {"revision": ranked.revision, "navigation": render_navigation(ranked)},
        }
    payload = build_c_context(ranked, root)
    payload["instructions"] = payload["instructions"].replace(
        "Candidates retain V1 rank and scores.",
        f"Use {variant} rank order. Local scores are not comparable across retrieval stages.",
    )
    return {"variant": variant, "context": asdict(ranked), "c_context": payload}


def render_hints(record: dict) -> str:
    payload = record["c_context"]
    return payload["navigation"] if record["variant"] == LIGHT else render_c_context(payload)


@dataclass
class BCStages(PatchStages):
    initial: RepoContext

    def diagnose(self, result: TestResult, context: RepoContext, diff: str, history: list[PatchCandidate]) -> Diagnosis:
        # B's original line numbers describe only the initial revision.
        if not diff and result.revision == context.revision == self.initial.revision:
            context = self.initial
        return super().diagnose(result, context, diff, history)


class MemberBCAgent(MemberCAgent):
    def __init__(self, model, env, *, retrieval: dict, **kwargs):
        super().__init__(model, env, **kwargs)
        initial = RepoContext.from_dict(retrieval["context"])
        if initial.revision != self.versions.base_revision or initial.revision != retrieval["c_context"]["revision"]:
            raise ValueError("B retrieval and C snapshots refer to different revisions")
        self.stages = BCStages(self.stages.service, self.stages.budget, initial)
        self.variant = retrieval["variant"]
        self.hints = render_hints(retrieval)
        self.injected = False

    def query(self) -> dict:
        if not self.injected:
            self.add_messages(
                self.model.format_message(
                    role="user",
                    content=PREFIX + self.hints,
                    extra={"source": "b42_initial_retrieval", "variant": self.variant},
                )
            )
            self.injected = True
            self.events.record(
                "b42_injected",
                variant=self.variant,
                candidates=len(self.stages.initial.snippets),
                revision=self.versions.base_revision,
                chars=len(self.hints),
            )
        return super().query()
