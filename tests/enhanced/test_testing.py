import json
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

from minisweagent.enhanced.testing import compare, discover, execute, select
from minisweagent.environments.local import LocalEnvironment


def fixture_env(root: Path, files: dict[str, str]) -> LocalEnvironment:
    for name, content in files.items():
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)
    return LocalEnvironment(cwd=str(root), env={"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})


def test_pytest_real_patch_preserves_same_named_test_evidence(tmp_path):
    env = fixture_env(
        tmp_path,
        {
            "calc.py": "def total(a, b):\n    return a - b\n",
            "tests/test_first.py": "from calc import total\ndef test_total():\n    assert total(2, 3) == 5\n",
            "tests/test_second.py": "from calc import total\ndef test_total():\n    assert total(0, 0) == 0\n",
        },
    )
    discovery = discover(env, python=sys.executable)
    assert discovery["status"] == "ok" and len(discovery["candidates"]) == 2
    plan = select(
        {"raw_issue": "total addition wrong", "symbols": ["total"]},
        {},
        "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@ def total(a, b):\n- return a-b\n+ return a+b\n",
        {},
        {
            "candidates": discovery,
            "python": sys.executable,
            "evidence_dir": tmp_path / "evidence",
            "max_tests": 2,
            "max_seconds": 30,
            "stop_after_failed_tier": False,
        },
    )
    before = execute(plan, env, "base")
    (tmp_path / "calc.py").write_text("def total(a, b):\n    return a + b\n")
    after = execute(plan, env, "candidate")
    comparison = compare(before, after)
    assert comparison["counts"]["fail_to_pass"] == 1 and comparison["counts"]["pass_to_pass"] == 1
    assert comparison["all_observed_pass"]
    assert "assert -1 == 5" in before["tests"]["tests/test_first.py::test_total"]["diagnostic"]
    assert len({row["log"] for row in after["tests"].values()}) == 2
    assert all(Path(row["log"]).is_file() for row in before["tests"].values())
    assert json.loads((Path(after["evidence_dir"]) / "results.json").read_text())["revision"] == "candidate"
    assert json.loads(json.dumps(plan))["tests"] == plan["tests"]


def test_unittest_real_none_handling_patch_and_skipped_case(tmp_path):
    env = fixture_env(
        tmp_path,
        {
            "settings.py": "def normalize(value):\n    return str(value).strip()\n",
            "test_settings.py": """import unittest
from settings import normalize
class TestSettings(unittest.TestCase):
    def test_missing(self): self.assertEqual(normalize(None), '')
    def test_trim(self): self.assertEqual(normalize(' a '), 'a')
    @unittest.skip('optional integration')
    def test_optional(self): pass
""",
        },
    )
    discovery = discover(env, python=sys.executable, runner="unittest")
    assert discovery["status"] == "ok" and len(discovery["candidates"]) == 3
    plan = select(
        {"keywords": ["missing"]},
        {},
        {"paths": ["settings.py"]},
        {},
        {
            "candidates": discovery,
            "python": sys.executable,
            "evidence_dir": tmp_path / "evidence",
            "max_tests": 3,
            "max_seconds": 20,
            "stop_after_failed_tier": False,
        },
    )
    before = execute(plan, env, "base")
    (tmp_path / "settings.py").write_text("def normalize(value):\n    return '' if value is None else value.strip()\n")
    after = execute(plan, env, "candidate")
    assert "AssertionError:" in before["tests"]["test_settings.TestSettings.test_missing"]["diagnostic"]
    assert compare(before, after)["counts"] == {
        "fail_to_pass": 1,
        "pass_to_pass": 1,
        "pass_to_fail": 0,
        "fail_to_fail": 0,
        "inconclusive": 1,
        "missing_before": 0,
        "missing_after": 0,
    }
    assert not compare(before, after)["all_observed_pass"]


def test_real_timeout_process_exit_skip_and_collection_failure(tmp_path):
    env = fixture_env(
        tmp_path,
        {
            "test_behavior.py": """import os
import time
import pytest
def test_timeout(): time.sleep(30)
def test_exit(): os._exit(0)
def test_skip(): pytest.skip('optional')
@pytest.fixture
def bad_setup(): raise RuntimeError('broken setup')
def test_setup_error(bad_setup): pass
""",
        },
    )
    discovery = discover(env, python=sys.executable)
    assert discovery["status"] == "ok"
    discovery["candidates"].append(
        {"id": "test_behavior.py::test_gone", "path": "test_behavior.py", "runner": "pytest"}
    )
    plan = select(
        {},
        {},
        "",
        {},
        {
            "candidates": discovery,
            "python": sys.executable,
            "evidence_dir": tmp_path / "evidence",
            "max_tests": 5,
            "max_seconds": 60,
            "timeout_per_test": 10,
        },
    )
    report = execute(plan, env, "abnormal")
    statuses = {name.rsplit("::", 1)[-1]: row["status"] for name, row in report["tests"].items()}
    assert statuses == {
        "test_exit": "no_result",
        "test_skip": "skipped",
        "test_timeout": "timeout",
        "test_setup_error": "error",
        "test_gone": "error",
    }
    assert not report["complete"] and not compare(report, report)["all_observed_pass"]
    missing = {"tests": {key: value for key, value in report["tests"].items() if not key.endswith("test_exit")}}
    assert compare(missing, report)["counts"]["missing_before"] == 1
    assert compare(report, missing)["counts"]["missing_after"] == 1
    assert not compare(missing, report)["all_observed_pass"]


def test_selection_graph_formula_budget_layers_and_unsorted_ablation(tmp_path):
    candidates = [
        {
            "id": "tests/test_misc.py::test_misc",
            "path": "tests/test_misc.py",
            "symbol": "test_misc",
            "estimated_seconds": 2,
        },
        {
            "id": "tests/test_api.py::test_sum",
            "path": "tests/test_api.py",
            "symbol": "test_sum",
            "estimated_seconds": 2,
        },
        {"id": "core.py::test_direct", "path": "core.py", "symbol": "test_direct", "estimated_seconds": 2},
        {"id": "tests/test_slow.py::test_slow", "path": "tests/test_slow.py", "estimated_seconds": 100},
    ]
    graph = {
        "nodes": [
            {"id": "sum", "path": "core.py", "symbol": "sum"},
            {"id": "test_sum", "path": "tests/test_api.py", "symbol": "test_sum"},
        ],
        "edges": [{"source": "test_sum", "target": "sum"}],
    }
    budget = {"candidates": candidates, "max_tests": 3, "max_seconds": 6, "evidence_dir": tmp_path}
    history = {"tests/test_api.py::test_sum": {"failed": True}}
    plan = select({"keywords": ["sum"]}, graph, {"paths": ["core.py"]}, history, budget)
    assert [row["tier"] for row in plan["tests"]] == ["direct", "related", "regression"]
    related = next(row for row in plan["tests"] if row["tier"] == "related")
    assert {key: related["components"][key] for key in ("D", "R", "H", "cost")} == {
        "D": 0.5,
        "R": 1,
        "H": 1,
        "cost": 1 / 3,
    }
    assert related["score"] == pytest.approx(0.45 * 0.5 + 0.25 + 0.2 - 0.1 / 3)
    assert plan["estimated_seconds"] == 6 and "tests/test_slow.py::test_slow" in plan["omitted"]
    assert (
        select({}, graph, {}, history, budget | {"ranked": False, "max_tests": 1})["tests"][0]["id"]
        == candidates[0]["id"]
    )
    assert select({}, {}, "", {}, budget | {"max_tests": 0})["tests"] == []
    with pytest.raises(ValueError, match="candidates"):
        select({}, {}, "", {}, {})
    with pytest.raises(ValueError, match="failed discovery"):
        select({}, {}, "", {}, {"candidates": {"status": "discovery_error"}})


def test_collection_error_retains_visible_file_fallback_and_issue_model(tmp_path):
    class IssueContext(BaseModel):
        raw_issue: str = "working regression"
        keywords: list[str] = []
        paths: list[str] = []
        symbols: list[str] = []

    env = fixture_env(
        tmp_path, {"test_good.py": "def test_working(): assert True\n", "test_broken.py": "def test_broken(\n"}
    )
    discovery = discover(env, python=sys.executable)
    assert discovery["status"] == "fallback" and "SyntaxError" in discovery["error"]
    assert any(row.get("fallback") and row["path"] == "test_broken.py" for row in discovery["candidates"])
    plan = select(
        IssueContext(),
        {},
        "",
        {},
        {
            "candidates": discovery,
            "python": sys.executable,
            "evidence_dir": tmp_path / "evidence",
            "max_tests": 3,
            "max_seconds": 15,
        },
    )
    assert plan["discovery"]["status"] == "fallback" and "SyntaxError" in plan["discovery"]["error"]
    report = execute(plan, env, "broken-collection")
    assert report["tests"]["test_broken.py"]["status"] == "error"
    assert report["tests"]["test_good.py::test_working"]["status"] == "passed"
    assert not report["complete"]
    (tmp_path / "test_broken.py").write_text("def test_broken(): assert True\n")
    repaired = execute(plan, env, "repaired-collection")
    assert repaired["tests"]["test_broken.py"]["status"] == "passed"
    assert repaired["tests"]["test_broken.py"]["observed_tests"] == {
        "test_broken.py::test_broken": {"status": "passed", "duration": pytest.approx(0, abs=0.5)}
    }
    assert compare(report, repaired)["counts"]["inconclusive"] == 1


def test_wall_clock_budget_stops_remaining_real_commands(tmp_path):
    env = fixture_env(
        tmp_path, {"test_budget.py": "import time\ndef test_first(): time.sleep(8)\ndef test_second(): assert True\n"}
    )
    plan = select(
        {},
        {},
        "",
        {},
        {
            "candidates": [
                {"id": "test_budget.py::test_first", "estimated_seconds": 0.001},
                {"id": "test_budget.py::test_second", "estimated_seconds": 0.001},
            ],
            "max_tests": 2,
            "max_seconds": 0.05,
            "timeout_per_test": 0.05,
            "ranked": False,
            "python": sys.executable,
            "evidence_dir": tmp_path / "evidence",
        },
    )
    report = execute(plan, env, "bounded")
    assert report["tests"]["test_budget.py::test_first"]["status"] == "timeout"
    assert report["tests"]["test_budget.py::test_second"]["status"] == "budget_exhausted"
    assert report["duration"] < 3 and not report["complete"]


def test_callgraph_same_named_symbols_and_same_file_tests_do_not_leak(tmp_path):
    candidates = [
        {"id": "tests/test_pair.py::test_a", "path": "tests/test_pair.py", "symbol": "test_a"},
        {"id": "tests/test_pair.py::test_b", "path": "tests/test_pair.py", "symbol": "test_b"},
        {"id": "other/test_pair.py::test_a", "path": "other/test_pair.py", "symbol": "test_a"},
        {"id": "other/test_pair.py::helper", "path": "other/test_pair.py", "symbol": "helper"},
    ]
    graph = {
        "nodes": [
            {"id": "a_helper", "path": "a.py", "symbol": "helper"},
            {"id": "b_helper", "path": "b.py", "symbol": "helper"},
            {"id": candidates[0]["id"], "path": "tests/test_pair.py", "symbol": "test_a"},
            {"id": candidates[1]["id"], "path": "tests/test_pair.py", "symbol": "test_b"},
            {"id": "other_test", "path": "other/test_pair.py", "symbol": "test_a"},
        ],
        "edges": [
            {"source": candidates[0]["id"], "target": "a_helper"},
            {"source": candidates[1]["id"], "target": "b_helper"},
        ],
    }
    plan = select(
        {},
        graph,
        {"paths": ["a.py"], "symbols": ["helper"]},
        {},
        {"candidates": candidates, "max_tests": 4, "max_seconds": 10, "evidence_dir": tmp_path},
    )
    assert {row["id"]: row["components"]["D"] for row in plan["ranked"]} == {
        candidates[0]["id"]: 0.5,
        candidates[1]["id"]: 0,
        candidates[2]["id"]: 0,
        candidates[3]["id"]: 0,
    }
    mismatched_label = candidates[1] | {"symbol": "test_a"}
    assert (
        select({}, graph, {"paths": ["a.py"]}, {}, {"candidates": [mismatched_label]})["tests"][0]["components"]["D"]
        == 0
    )


def test_real_staged_gate_can_continue_for_paired_baseline_or_disable_ranking(tmp_path):
    env = fixture_env(
        tmp_path,
        {
            "test_direct.py": "def test_bug(): assert False\n",
            "test_regression.py": "from pathlib import Path\ndef test_stable():\n    Path('regression-ran').write_text('ran')\n    assert True\n",
        },
    )
    candidates = [
        {"id": "test_regression.py::test_stable", "path": "test_regression.py", "symbol": "test_stable"},
        {"id": "test_direct.py::test_bug", "path": "test_direct.py", "symbol": "test_bug"},
    ]
    budget = {
        "candidates": candidates,
        "python": sys.executable,
        "evidence_dir": tmp_path / "evidence",
        "max_tests": 2,
        "max_seconds": 20,
    }
    plan = select({}, {}, {"paths": ["test_direct.py"]}, {}, budget)
    gated = execute(plan, env, "gated")
    assert gated["tests"][candidates[0]["id"]]["status"] == "blocked_by_failed_tier"
    assert not (tmp_path / "regression-ran").exists()
    continued = execute(plan | {"stop_after_failed_tier": False}, env, "paired-baseline")
    assert continued["tests"][candidates[0]["id"]]["status"] == "passed"
    assert (tmp_path / "regression-ran").read_text() == "ran"
    ablation = execute(select({}, {}, {"paths": ["test_direct.py"]}, {}, budget | {"ranked": False}), env, "ablation")
    assert list(ablation["tests"]) == [row["id"] for row in candidates]
    assert ablation["tests"][candidates[0]["id"]]["status"] == "passed"
    assert not compare(gated, continued)["all_observed_pass"]
