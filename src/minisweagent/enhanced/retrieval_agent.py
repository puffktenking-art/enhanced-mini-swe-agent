"""Original mini agent with one initial repository-context injection (B 4.2)."""

import subprocess
import time
from dataclasses import asdict, replace
from pathlib import Path

from minisweagent.agents.default import DefaultAgent
from minisweagent.enhanced.repository.c_context import build_c_context, render_c_context
from minisweagent.enhanced.repository.context_pack import context_page
from minisweagent.enhanced.repository.retrieval import retrieve_variant
from minisweagent.enhanced.repository.shared_context import render_full_context


class RetrievalAgent(DefaultAgent):
    def __init__(self, model, env, *, repository_root: str, base_commit: str,
                 retrieval_variant: str = "issue_graph", full_context: bool = False, embed=None,
                 deduplicate_context: bool = False, c_context: bool = False, **kwargs):
        super().__init__(model, env, **kwargs)
        self.retrieval_variant = retrieval_variant
        self.embed = embed
        self.full_context = full_context
        self.deduplicate_context = deduplicate_context
        self.c_context = c_context
        if c_context and (retrieval_variant != "issue_graph" or not full_context or deduplicate_context):
            raise ValueError("C context requires V1 issue_graph, full_context and no separate deduplication flag")
        if deduplicate_context and not full_context:
            raise ValueError("Shared-source context requires full_context to preserve all candidate code")
        self.repository_root = Path(repository_root).resolve()
        self.base_commit = base_commit
        self.retrieval_record = {}
        self._context_pending = False

    def run(self, task: str = "", **kwargs) -> dict:
        revision = subprocess.check_output(
            ["git", "-C", str(self.repository_root), "rev-parse", "HEAD"], text=True
        ).strip()
        dirty = subprocess.check_output(
            ["git", "-C", str(self.repository_root), "status", "--porcelain"], text=True
        ).strip()
        actual = self.env.execute({"command": "git rev-parse HEAD && git status --porcelain"})
        if revision != self.base_commit or dirty or actual.get("returncode") != 0 or actual["output"].strip() != revision:
            raise ValueError("Retrieval and execution require clean checkouts at the same task base_commit")
        started = time.monotonic()
        context = retrieve_variant(self.repository_root, revision, task,
                                   variant=self.retrieval_variant, top_k=8, embed=self.embed)
        selected = select_context_hits(context.hits)
        page = context_page(replace(context, hits=selected), count=3)
        text = page.text[:20000]
        if len(page.text) > len(text):
            text += "\n[Context truncated; read the current file before editing.]"
        if self.full_context:
            selected = context.hits
            text, packing = render_full_context(context, deduplicate=self.deduplicate_context)
        self.retrieval_record = {
            "variant": self.retrieval_variant, "context": asdict(context), "injected_text": text,
            "context_policy": "full_module_output" if self.full_context else "top3",
            "selected_hits": [asdict(hit) for hit in selected],
            "embedding": {"requests": getattr(self.embed, "requests", 0),
                          "tokens": getattr(self.embed, "tokens", 0)},
            "seconds": time.monotonic() - started, "injected": False,
        }
        if self.full_context and self.deduplicate_context:
            self.retrieval_record["context_packing"] = packing
            self.retrieval_record["context_policy"] = "shared_source_v1"
        if self.c_context:
            payload = build_c_context(context, self.repository_root)
            self.retrieval_record.update(context_policy="c_context_v1", c_context=payload,
                                         injected_text=render_c_context(payload))
        self._context_pending = True
        return super().run(task, **kwargs)

    def query(self) -> dict:
        if self._context_pending:
            self.add_messages(self.model.format_message(
                role="user",
                content="Repository search hints from B 4.2 (not verified answers). These excerpts describe the "
                "initial checkout. Inspect current files before editing; use your normal shell tools as needed.\n\n"
                + self.retrieval_record["injected_text"],
                extra={"source": "b42_initial_retrieval"},
            ))
            self._context_pending = False
            self.retrieval_record["injected"] = True
        return super().query()

    def serialize(self, *extra_dicts) -> dict:
        return super().serialize({"info": {"b42": self.retrieval_record}}, *extra_dicts)


def select_context_hits(hits: list) -> list:
    """Preserve the retriever's order without promoting graph neighbors."""
    return hits[:3]
