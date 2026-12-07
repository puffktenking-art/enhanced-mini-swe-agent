import json
from pathlib import Path

import pytest

from minisweagent.enhanced.context_pack import context_page
from minisweagent.enhanced.controller import Action, Budget, Event, RepairController
from minisweagent.enhanced.evaluate_functions import first_rank, matches
from minisweagent.enhanced.evaluate_retrieval import evaluate_with_details, markdown_report
from minisweagent.enhanced.feedback import from_test_failure
from minisweagent.enhanced.repair_session import RepairSession
from minisweagent.enhanced.retrieval import (
    RepositoryIndex,
    Snippet,
    build_index,
    issue_hint_scores,
    issue_location_scores,
    retrieve,
    retrieve_variant,
)
from minisweagent.enhanced.semantic import cached_embedder, cosine_scores, reciprocal_rank_fusion
from minisweagent.enhanced.visualize_graph import render_graph
from minisweagent.enhanced.visualize_retrieval import render_retrieval


def test_repository_index_and_failure_feedback(tmp_path: Path) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "utils.py").write_text("def normalize(value):\n    return value.strip()\n", encoding="utf-8")
    (package / "config.py").write_text(
        "from app.utils import normalize as clean\n\ndef parse_config(value):\n    return clean(value)\n",
        encoding="utf-8",
    )
    snippets, edges, errors, calls = build_index(tmp_path)
    assert not errors
    assert "app/utils.py" in edges["app/config.py"]
    assert ("app/config.py:parse_config", "app.utils.normalize") in calls
    assert any(s.path == "app/config.py" and s.symbol == "parse_config" and s.start_line == 3 for s in snippets)
    feedback = from_test_failure(
        "configuration parsing fails",
        "test_parse",
        'File "app/utils.py", line 2, in normalize\nValueError: invalid value',
    )
    result = retrieve(tmp_path, "sample", "configuration parsing fails", feedback=feedback, top_k=3)
    assert result.hits[0].path == "app/utils.py"
    assert result.hits[0].reason == "test failure"


def test_controller_success_rollback_and_bounds() -> None:
    controller = RepairController(Budget(3, 2, 2))
    assert controller.decide(Event.START).action == Action.SEARCH
    assert controller.decide(Event.SEARCH_READY).action == Action.PATCH
    controller.record_usage(model_calls=1, repair_attempts=1)
    assert controller.decide(Event.PATCH_READY).action == Action.TEST
    controller.record_usage(test_runs=1)
    assert controller.decide(Event.REGRESSION, target_snapshot="before-patch").action == Action.ROLLBACK
    assert controller.decide(Event.ROLLBACK_DONE).action == Action.TEST
    assert controller.decide(Event.TEST_PASSED).action == Action.FINALIZE
    assert len(controller.history) == 6

    empty = RepairController(Budget(1, 1, 1))
    assert empty.decide(Event.START).action == Action.SEARCH
    assert empty.decide(Event.SEARCH_EMPTY).action == Action.SEARCH
    assert empty.decide(Event.SEARCH_EMPTY).action == Action.STOP
    with pytest.raises(ValueError, match="budget counters"):
        empty.record_usage(model_calls=2)

    failure = RepairController(Budget(2, 1, 2, tokens_left=100, cost_usd_left=0.1))
    assert failure.decide(Event.START).action == Action.SEARCH
    assert failure.decide(Event.SEARCH_READY).action == Action.PATCH
    assert failure.decide(Event.PATCH_READY).action == Action.TEST
    assert failure.decide(Event.TEST_FAILED).action == Action.DIAGNOSE
    assert failure.decide(Event.DIAGNOSIS_NEW_LOCATION, query="traceback path").action == Action.SEARCH
    assert failure.decide(Event.SEARCH_READY).action == Action.PATCH
    failure.record_usage(model_calls=2, tokens=100, cost_usd=0.1)
    assert failure.decide(Event.PATCH_FAILED).action == Action.STOP
    with pytest.raises(ValueError, match="invalid after"):
        failure.decide(Event.TEST_PASSED)


def test_semantic_ranking_contract() -> None:
    def embed(texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] if "config" in text else [0.0, 1.0] for text in texts]

    assert cosine_scores("config", ["config parser", "image loader"], embed) == [1.0, 0.0]
    assert reciprocal_rank_fusion([[1, 2], [2, 1]])[1] == reciprocal_rank_fusion([[1, 2], [2, 1]])[2]
    with pytest.raises(ValueError, match="number of vectors"):
        cosine_scores("config", ["config parser"], lambda _: [[1.0]])


def test_index_refresh_and_two_hop_graph(tmp_path: Path) -> None:
    for name, code in {
        "first.py": "import second\ndef first():\n    return second.middle()\n",
        "second.py": "import third\ndef middle():\n    return third.last()\n",
        "third.py": "def last():\n    return 1\n",
    }.items():
        (tmp_path / name).write_text(code, encoding="utf-8")
    index = RepositoryIndex.create(tmp_path, "v1")
    assert index.neighbors("first.py", direction="out", hops=2) == ["second.py", "third.py"]
    assert index.neighbors("third.py", direction="in", hops=2) == ["first.py", "second.py"]
    (tmp_path / "second.py").write_text("def middle():\n    return 2\n", encoding="utf-8")
    index.refresh("v2", {"second.py"})
    assert index.neighbors("first.py", direction="out", hops=2) == ["second.py"]
    with pytest.raises(ValueError, match="does not match"):
        retrieve(tmp_path, "v1", "middle", index=index)
    assert retrieve(tmp_path, "v2", "middle", index=index).revision == "v2"


def test_dynamic_calls_unknown_and_cache(tmp_path: Path) -> None:
    (tmp_path / "plugin.py").write_text(
        "def run(value):\n    return value.transform()\n",
        encoding="utf-8",
    )
    _, _, _, calls = build_index(tmp_path)
    assert ("plugin.py:run", "unknown:value.transform") in calls
    batches: list[list[str]] = []

    def provider(texts: list[str]) -> list[list[float]]:
        batches.append(texts)
        return [[float(len(text))] for text in texts]

    embed = cached_embedder(provider, "sample-model", tmp_path / "cache")
    assert embed(["a", "b", "a"]) == [[1.0], [1.0], [1.0]]
    assert embed(["a", "b"]) == [[1.0], [1.0]]
    assert batches == [["a", "b"]]
    cached_embedder(provider, "next-model", tmp_path / "cache")(["a"])
    assert batches[-1] == ["a"]


def test_controller_duplicate_failure_and_environment_error() -> None:
    controller = RepairController(Budget(5, 3, 3))
    assert controller.decide(Event.START).action == Action.SEARCH
    assert controller.decide(Event.SEARCH_READY).action == Action.PATCH
    assert controller.decide(Event.PATCH_READY, candidate_hash="same-diff").action == Action.TEST
    assert controller.decide(Event.TEST_FAILED, failure_fingerprint="same-traceback").action == Action.DIAGNOSE
    assert controller.decide(Event.DIAGNOSIS_REVISE).action == Action.PATCH
    assert controller.decide(Event.PATCH_READY, candidate_hash="same-diff").action == Action.STOP

    repeated = RepairController(Budget(5, 3, 3))
    repeated.decide(Event.START)
    repeated.decide(Event.SEARCH_READY)
    repeated.decide(Event.PATCH_READY)
    repeated.decide(Event.TEST_FAILED, failure_fingerprint="same-traceback")
    repeated.decide(Event.DIAGNOSIS_REVISE)
    repeated.decide(Event.PATCH_READY)
    assert repeated.decide(Event.TEST_FAILED, failure_fingerprint="same-traceback").action == Action.STOP
    environment = RepairController(Budget(1, 1, 1))
    assert environment.decide(Event.ENVIRONMENT_ERROR).action == Action.STOP


def test_per_issue_report_and_graph_render(tmp_path: Path) -> None:
    task_dir = tmp_path / "issue-1"
    repo = task_dir / "repo"
    repo.mkdir(parents=True)
    (repo / "main.py").write_text("import helper\ndef run():\n    return helper.fix()\n", encoding="utf-8")
    (repo / "helper.py").write_text("def fix():\n    return True\n", encoding="utf-8")
    (task_dir / "task.json").write_text(
        json.dumps({"instance_id": "issue-1", "base_commit": "revision", "problem_statement": "helper fix"}),
        encoding="utf-8",
    )
    (task_dir / "labels.json").write_text(json.dumps({"changed_files": ["helper.py"]}), encoding="utf-8")
    summary, details = evaluate_with_details(tmp_path, 2)
    assert summary["bm25"]["tasks"] == 1
    assert details[0]["instance_id"] == "issue-1"
    assert details[0]["bm25"]["first_correct_rank"] is not None
    assert "issue-1" in markdown_report(summary, details, 2)
    graph = render_graph(RepositoryIndex.create(repo, "revision"), "main.py")
    assert "flowchart LR" in graph
    assert "main.py" in graph and "helper.py" in graph
    assert "main.py:run" in graph


def test_retrieval_graph_uses_actual_ranked_hits() -> None:
    result = {
        "revision": "sample",
        "hits": [
            {"path": "a.py", "symbol": "run", "start_line": 3, "reason": "BM25", "score": 5.0},
            {"path": "b.py", "symbol": "helper", "start_line": 2, "reason": "import graph", "score": 2.0},
        ],
        "relations": [["a.py", "b.py"]],
    }
    drawing = render_retrieval(result)
    assert "#1 a.py" in drawing and "#2 b.py" in drawing
    assert "f0 --> f1" in drawing
    assert "绿色" in drawing


def test_issue_named_method_gets_higher_priority() -> None:
    snippets = [
        Snippet("widget.py", "Widget.to_json_dict", 200, 210, "def to_json_dict(self): return {}"),
        Snippet("values.py", "convert_value", 10, 20, "def convert_value(raw): return raw"),
    ]
    scores = issue_hint_scores(snippets, "Widget.to_json_dict fails when suppress_invalid_tags=True")
    assert scores[0] > scores[1] + 80


def test_function_targets_and_staged_context(tmp_path: Path) -> None:
    (tmp_path / "module.py").write_text(
        "class Widget:\n    def wrong(self):\n        return 1\n    def fix(self):\n        return 2\n",
        encoding="utf-8",
    )
    context = retrieve(tmp_path, "base", "Widget.fix fails", top_k=4)
    first = context_page(context, count=1)
    later = context_page(context, start=1, count=3)
    assert first.has_more and "Rank 1:" in first.text
    assert "Rank 1:" not in later.text
    assert first.text.count("Symbol:") == 1
    assert first.text.count("Reason:") == 1
    assert later.end_rank <= len(context.hits)
    hits = [{"path": hit.path, "symbol": hit.symbol, "line": hit.start_line} for hit in context.hits]
    assert first_rank(hits, [{"path": "module.py", "symbol": "Widget.fix"}]) == 1
    assert not matches(hits[0], {"path": "module.py", "symbol": "Widget.wrong"})
    bm25 = retrieve_variant(tmp_path, "base", "Widget.fix fails", variant="bm25", top_k=4)
    assert all(hit.reason == "BM25" for hit in bm25.hits)
    with pytest.raises(ValueError, match="requires an embedder"):
        retrieve_variant(tmp_path, "base", "Widget.fix fails", variant="issue_graph_embedding")


def test_traceback_location_and_weak_generic_path_hint() -> None:
    snippets = [
        Snippet("astroid/raw_building.py", "InspectBuilder", 300, 400, "class InspectBuilder: ..."),
        Snippet("astroid/raw_building.py", "InspectBuilder.imported_member", 443, 480, "def imported_member(): ..."),
        Snippet("astroid/__init__.py", "<module>", 1, 3, "import astroid"),
    ]
    assert issue_location_scores(snippets, "astroid/raw_building.py:470: FutureWarning") == [0.0, 80.0, 0.0]
    assert issue_location_scores(snippets, "The problem is in `raw_building.py` at line 470.") == [0.0, 80.0, 0.0]
    assert issue_hint_scores(snippets, "missing __init__.py")[-1] < 20


def test_repair_session_researches_after_visible_test_failure(tmp_path: Path) -> None:
    (tmp_path / "first.py").write_text("def first():\n    return 1\n", encoding="utf-8")
    (tmp_path / "helper.py").write_text("def helper():\n    return 2\n", encoding="utf-8")
    session = RepairSession.create(tmp_path, "base", "first returns wrong result", Budget(3, 2, 2))
    assert session.start().action == Action.SEARCH
    initial = session.search()
    assert initial.decision.action == Action.PATCH
    assert initial.first_page.text
    assert session.patch_ready("diff --git a/first.py b/first.py").action == Action.TEST
    assert session.test_result(False, "test_first", 'File "helper.py", line 1, in helper\nValueError: bad').action == Action.DIAGNOSE
    assert session.diagnosis(new_location=True).action == Action.SEARCH
    updated = session.search()
    assert updated.decision.action == Action.PATCH
    assert any(hit.path == "helper.py" and hit.reason == "test failure" for hit in updated.context.hits)
    assert len(session.searches) == 2
    (tmp_path / "helper.py").write_text("def helper():\n    return 3\n", encoding="utf-8")
    session.refresh("patched", {"helper.py"})
    assert any("return 3" in snippet.text for snippet in session.index.snippets if snippet.path == "helper.py")
