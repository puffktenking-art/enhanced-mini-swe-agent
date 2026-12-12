"""Choose initial B hints without changing the underlying V1 ranking."""

from dataclasses import dataclass

from ..retrieval import RepoContext
from ..shared_context import local_encoding
from .confidence import Confidence, assess
from .evidence import SourceMap
from .navigation import PREFIX, render_navigation

ADAPTIVE = "V4-Confidence"
DYNAMIC = "V4-Dynamic"


@dataclass(frozen=True)
class Delivery:
    confidence: Confidence
    text: str
    tokens: int
    shown: int


def addresses(context: RepoContext, budget: int = 400) -> tuple[str, int]:
    enc = local_encoding()
    if enc is None:
        raise ValueError("Prepare the o200k_base cache before requesting B hints")
    lines = ["Unverified locations. Prefer your own evidence when it disagrees."]
    for i, h in enumerate(context.hits, 1):
        line = f"#{i} {h.path}:{h.start_line}-{h.end_line} {h.symbol}"
        if len(enc.encode_ordinary(PREFIX + "\n".join([*lines, line]))) > budget:
            break
        lines.append(line)
    return ("\n".join(lines) if len(lines) > 1 else ""), len(lines) - 1


def deliver(issue: str, context: RepoContext, sources: SourceMap) -> Delivery:
    evidence = assess(issue, context, sources)
    if evidence.level == "low":
        return Delivery(evidence, "", 0, 0)
    enc = local_encoding()
    if enc is None:
        raise ValueError("Prepare the o200k_base cache before requesting B hints")
    if evidence.level == "high":
        text, shown = render_navigation(context), len(context.hits)
        if len(enc.encode_ordinary(PREFIX + text)) > 500:
            text, shown = addresses(context, 500)
    else:
        text, shown = addresses(context)
    return Delivery(evidence, text, len(enc.encode_ordinary(PREFIX + text)) if text else 0, shown)
