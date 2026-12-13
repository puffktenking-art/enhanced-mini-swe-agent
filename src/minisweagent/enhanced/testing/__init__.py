"""Visible-test selection and revision comparison, with no model or hidden-test access.

``discovery = discover(env)`` returns a report with ``candidates``. Pass that list
as ``budget['candidates']`` to ``select(issue, graph, patch, history, budget)``.
Budget limits: ``max_tests`` (count), ``max_seconds`` (estimated selection cost
and actual execution wall time), ``timeout_per_test`` (seconds). Estimates come
from candidate ``estimated_seconds`` or history ``duration``, defaulting to 1s.
Run the SAME plan on both revisions; ``revision`` labels evidence only and does
not check out code. ``execute`` stores stdout and JSON under ``evidence_dir``.

Graph accepts {nodes: [{id, path, symbol}], edges: [{source, target}]} or an
object exposing to_dict(). Full pytest nodeids / unittest ids identify tests.
History maps those ids to {failed: bool, duration: seconds}. Budget also accepts
``python``, ``evidence_dir`` and ``tier_quotas`` (direct/related/regression counts).
``ranked=False`` disables sorting and tier quotas, preserving discovery order for
an ablation. Failed collection retains diagnostics and returns file candidates
with ``status='fallback'``; those files must actually execute to produce passes.
Execution is staged direct/related/regression by default: any non-pass in an
earlier tier blocks later tiers. Set ``stop_after_failed_tier=False`` for paired
baseline/candidate evidence. Unranked ablations never reorder or gate tiers.
"""

from minisweagent.enhanced.testing.core import compare, discover, execute, select
from minisweagent.enhanced.testing.feedback import summarize_feedback

__all__ = ["compare", "discover", "execute", "select", "summarize_feedback"]
