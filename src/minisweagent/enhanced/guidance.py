"""B4.2 advice for a native mini action loop. No patch or test dependencies."""

from dataclasses import asdict, dataclass

from minisweagent.agents.default import DefaultAgent

from .repository.c_context import build_c_context, render_c_context
from .repository.retrieval import RepoContext, RepositoryIndex
from .repository.shared_context import local_encoding
from .repository.v3 import retrieve_v3
from .repository.v4.catalog import Catalog
from .repository.v4.evidence import Anchor, SourceMap
from .repository.v4.focus import FOCUS, focus
from .repository.v4.links import LINKED, linked_delivery
from .repository.v4.navigation import LIGHT, PREFIX, render_navigation
from .repository.v4.policy import ADAPTIVE, DYNAMIC, deliver
from .repository.v4.reretrieve import FollowUp
from .repository.v4.signals import grounded_lines
from .repository.v4.trace import TRACE, traced_delivery

COMBINED = "V4"
GUARDED = "V4-Guarded"
VARIANTS = ("V1", LIGHT, ADAPTIVE, DYNAMIC, FOCUS, COMBINED, GUARDED, LINKED, TRACE)


@dataclass
class Guidance:
    variant: str
    ranked: RepoContext
    text: str
    shown: int
    tokens: int
    confidence: str
    follow: FollowUp | None
    links: tuple[Anchor, ...] = ()
    tests: Catalog | None = None


def guidance(index: RepositoryIndex, issue: str, variant: str) -> Guidance:
    if variant not in VARIANTS:
        raise ValueError(f"Unknown delivery {variant}")
    ranked = retrieve_v3(index, issue, "V1")
    enc = local_encoding()
    if enc is None:
        raise ValueError("Prepare the o200k_base cache")
    sources = SourceMap(index)
    if variant in (FOCUS, COMBINED, GUARDED, LINKED, TRACE):
        ranked = focus(index, issue, ranked, sources)
    confidence = "disabled"
    links = ()
    shown = len(ranked.hits)
    if variant == "V1":
        payload = build_c_context(ranked, index.root)
        payload["instructions"] = payload["instructions"].replace(
            "Candidates retain V1 rank and scores.",
            "Use V1 rank order. Local scores are not comparable across retrieval stages.",
        )
        text = PREFIX + render_c_context(payload)
    elif variant in (LIGHT, FOCUS):
        text = PREFIX + render_navigation(ranked)
    else:
        if variant == TRACE:
            presentation, links = traced_delivery(index, issue, ranked, sources)
        elif variant == LINKED:
            presentation, links = linked_delivery(index, issue, ranked, sources)
        else:
            presentation = deliver(issue, ranked, sources)
        text = PREFIX + presentation.text if presentation.text else ""
        shown, confidence = presentation.shown, presentation.confidence.level
    follow = FollowUp(index, issue, ranked, shown) if variant in (DYNAMIC, COMBINED, GUARDED, LINKED, TRACE) else None
    if follow:
        follow.seen.update(links)
    return Guidance(variant, ranked, text, shown, len(enc.encode_ordinary(text)), confidence, follow, links)


class HintMixin:
    """Add hints between complete tool turns, never between tool call and response."""

    def __init__(self, *args, hints: Guidance, **kwargs):
        super().__init__(*args, **kwargs)
        self.hints = hints
        self._initial_pending = True
        self._pending: list[str] = []

    def query(self) -> dict:
        if self._initial_pending:
            if self.hints.text:
                self.add_messages(
                    self.model.format_message(
                        role="user",
                        content=self.hints.text,
                        extra={"source": "b42_initial_retrieval", "variant": self.hints.variant},
                    )
                )
            self._initial_pending = False
        for update in self._pending:
            self.add_messages(
                self.model.format_message(
                    role="user",
                    content=update,
                    extra={"source": "b42_follow_up", "variant": self.hints.variant},
                )
            )
        self._pending.clear()
        return super().query()

    def execute_actions(self, message: dict) -> list[dict]:
        start = len(self.messages)
        result = super().execute_actions(message)
        if self.hints.follow and not self._pending:
            follow = self.hints.follow
            actions = message.get("extra", {}).get("actions", [])
            commands = [a.get("command", "") for a in actions]
            read = tuple(location for command in commands for location in follow.read_locations(command))
            observations = [
                m
                for m in self.messages[start:]
                if m["role"] in {"tool", "user"}
                and isinstance(m.get("content"), str)
                and not m.get("extra", {}).get("source")
            ]
            if self.hints.variant in (GUARDED, LINKED, TRACE):
                visible = "\n".join(
                    grounded_lines(
                        command,
                        msg.get("extra", {}).get("raw_output", msg["content"]),
                        confidence=self.hints.confidence,
                    )
                    for command, msg in zip(commands, observations)
                )
            else:
                visible = "\n".join(m["content"] for m in observations)
            update = follow.observe(visible, read=read)
            if update:
                self._pending.append(update.text)
        return result

    def serialize(self, *extra_dicts) -> dict:
        updates = [asdict(x) for x in self.hints.follow.updates] if self.hints.follow else []
        report = {
            "variant": self.hints.variant,
            "revision": self.hints.ranked.revision,
            "confidence": self.hints.confidence,
            "shown": self.hints.shown,
            "initial_tokens": self.hints.tokens,
            "links": [asdict(link) for link in self.hints.links],
            "updates": updates,
        }
        return super().serialize({"info": {"b42_delivery": report}}, *extra_dicts)


class GuidedAgent(HintMixin, DefaultAgent):
    """Run B retrieval alone on the unmodified mini loop."""
