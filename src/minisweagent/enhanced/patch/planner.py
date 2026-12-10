import json
from dataclasses import asdict, dataclass

from ..contracts import Diagnosis, IssueContext, PatchCandidate, RepoContext, TestResult


@dataclass
class PatchConfig:
    patch_plan: bool = True
    structured_diagnosis: bool = True
    model_hypothesis: bool = False
    max_candidates: int = 3
    feedback_chars: int = 6000

    def __post_init__(self):
        if self.max_candidates < 1 or self.feedback_chars < 256:
            raise ValueError("A positive candidate count and at least 256 feedback characters are required")


def clipped(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    half = (limit - 20) // 2
    return text[:half] + "\n[... clipped ...]\n" + text[-half:]


def retrieval_feedback(observation: Diagnosis | TestResult, limit: int = 6000) -> dict:
    if isinstance(observation, Diagnosis):
        return observation.query_spec
    return {"revision": observation.revision, "raw_log": clipped(observation.raw_log(), limit)}


def messages(issue: IssueContext, context: RepoContext, observation: Diagnosis | TestResult | None,
             history: list[PatchCandidate], config: PatchConfig) -> list[dict]:
    instruction = (
        'Return one JSON object with "reason" (brief) and "edits" (list of {"path","old","new"}). '
        'Each old string must occur exactly once in the current file. Preserve indentation and newlines. '
        'Alternatively use "diff" for a full unified diff against the current revision, including new/deleted files. '
        'If a function tool is required, place that JSON in its command string. No shell commands. '
        'Use only the issue, retrieved code, visible test evidence and previous attempts. Preserve other behavior.'
    )
    if config.patch_plan:
        instruction += (' Include "plan" with "target_symbols" (array of strings), "steps" (nonempty array of '
                        'instruction strings, for example ["Update the returned value"]), "expected_effect" '
                        '(string), and "risk" (string).')
    feedback = None
    if isinstance(observation, Diagnosis):
        feedback = {"revision": observation.revision, "category": observation.category,
                    "observed": observation.evidence, "hypothesis": observation.hypothesis,
                    "next_check": observation.suggestion, "unknowns": observation.unknowns, "retrieval": observation.query_spec}
        feedback = clipped(json.dumps(feedback, ensure_ascii=False), config.feedback_chars)
    elif observation is not None:
        feedback = clipped(observation.raw_log(), config.feedback_chars)
    payload = {"issue": asdict(issue), "current_repository": asdict(context), "test_feedback": feedback,
               "previous_attempts": [{"candidate_id": p.candidate_id, "base_revision": p.base_revision,
                                      "diff": clipped(p.diff, 4000), "reason": p.reason} for p in history[-4:]]}
    return [{"role": "system", "content": instruction}, {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
