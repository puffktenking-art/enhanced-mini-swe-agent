from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shlex
import time
import uuid
from collections import deque
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from minisweagent.environments.local import LocalEnvironment

_RUNNER = r"""
import importlib.util, json, pathlib, sys, traceback, unittest
p = json.loads(sys.argv[1])
out = {"candidates": [], "tests": {}, "error": ""}
runner = p["runner"]
if runner == "auto":
    runner = "pytest" if importlib.util.find_spec("pytest") else "unittest"
out["runner"] = runner
try:
    if runner == "pytest":
        import pytest
        class Plugin:
            def pytest_collectreport(self, report):
                if report.failed:
                    out["error"] += str(report.longrepr) + "\n"
            def pytest_collection_finish(self, session):
                if p["mode"] != "discover":
                    return
                root = pathlib.Path(str(getattr(session.config, "rootpath", session.config.rootdir)))
                out["candidates"] = [dict(id=t.nodeid, path=str(pathlib.Path(str(getattr(t, "path", t.fspath))).relative_to(root)),
                    symbol=t.name, runner="pytest") for t in session.items]
            def pytest_runtest_logreport(self, report):
                status = report.outcome
                if hasattr(report, "wasxfail"):
                    status = "xfailed" if report.skipped else "xpassed"
                if report.when != "call" and report.failed:
                    status = "error"
                if report.when == "call" or status in {"error", "skipped", "xfailed"}:
                    old = out["tests"].get(report.nodeid)
                    if not old or old["status"] != "error":
                        row = dict(status=status, duration=report.duration)
                        crash = getattr(report.longrepr, "reprcrash", None)
                        if report.failed and crash:
                            row["diagnostic"] = " ".join(crash.message.split())[:320]
                        out["tests"][report.nodeid] = row
        args = ["-q", "--tb=short", "-o", "addopts="]
        args += ["--collect-only"] if p["mode"] == "discover" else [p["id"]]
        out["returncode"] = int(pytest.main(args, plugins=[Plugin()]))
    else:
        loader = unittest.TestLoader()
        suite = loader.discover(".") if p["mode"] == "discover" else loader.loadTestsFromName(p["id"])
        def flatten(suite):
            for test in suite:
                if isinstance(test, unittest.TestSuite):
                    yield from flatten(test)
                else:
                    yield test
        for test in flatten(suite) if p["mode"] == "discover" else []:
            module = sys.modules.get(test.__class__.__module__)
            file = getattr(module, "__file__", "")
            path = str(pathlib.Path(file).resolve().relative_to(pathlib.Path.cwd())) if file else ""
            out["candidates"].append(dict(id=test.id(), path=path, symbol=test._testMethodName, runner="unittest"))
        if loader.errors:
            out["error"] = "\n".join(loader.errors)
            out["returncode"] = 2
        elif p["mode"] == "discover":
            out["returncode"] = 0
        else:
            class Result(unittest.TextTestResult):
                def record_problem(self, test, status, err):
                    message = traceback.format_exception_only(*err[:2])[-1].strip()[:320]
                    out["tests"][test.id()] = {"status": status, "diagnostic": message}
                def addSuccess(self, test):
                    super().addSuccess(test); out["tests"][test.id()] = {"status": "passed"}
                def addFailure(self, test, err):
                    super().addFailure(test, err)
                    self.record_problem(test, "failed", err)
                def addError(self, test, err):
                    super().addError(test, err)
                    self.record_problem(test, "error", err)
                def addSkip(self, test, reason):
                    super().addSkip(test, reason); out["tests"][test.id()] = {"status": "skipped"}
                def addExpectedFailure(self, test, err):
                    super().addExpectedFailure(test, err); out["tests"][test.id()] = {"status": "xfailed"}
                def addUnexpectedSuccess(self, test):
                    super().addUnexpectedSuccess(test); out["tests"][test.id()] = {"status": "xpassed"}
                def addSubTest(self, test, subtest, err):
                    super().addSubTest(test, subtest, err)
                    if err:
                        self.record_problem(test, "failed" if issubclass(err[0], test.failureException) else "error", err)
            result = unittest.TextTestRunner(resultclass=Result).run(suite)
            out["returncode"] = 0 if result.wasSuccessful() else 1
except BaseException as e:
    out["error"] = type(e).__name__ + ": " + str(e)
    out["returncode"] = 2
if p["mode"] == "discover" and out.get("returncode") != 0:
    known = {row["path"] for row in out["candidates"]}
    for file in sorted(pathlib.Path(".").rglob("*.py")):
        if any(part.startswith(".") or part in {"venv", "node_modules", "site-packages", "__pycache__"} for part in file.parts):
            continue
        if (file.name.startswith("test") or file.name.endswith("_test.py")) and str(file) not in known:
            out["candidates"].append(dict(id=str(file) if runner == "pytest" else str(file.with_suffix("")).replace("/", "."),
                path=str(file), symbol="", runner=runner, fallback=True))
print("\n" + p["marker"] + json.dumps(out))
"""


def _invoke(env: Any, payload: dict, python: str, timeout: float) -> tuple[dict, dict, float]:
    marker = "A7_TEST_" + uuid.uuid4().hex + ":"
    payload = payload | {"marker": marker}
    argv = [python, "-c", _RUNNER, json.dumps(payload)]
    # cmd.exe cannot parse a POSIX-quoted multiline Python command.
    command = argv if os.name == "nt" and isinstance(env, LocalEnvironment) else shlex.join(argv)
    start = time.perf_counter()
    try:
        raw = env.execute({"command": command}, timeout=timeout)
    except Exception as error:
        raw = {"returncode": -1, "output": "", "exception_info": f"{type(error).__name__}: {error}"}
    elapsed = time.perf_counter() - start
    output = str(raw.get("output", ""))
    lines = [line[len(marker) :] for line in output.splitlines() if line.startswith(marker)]
    try:
        data = json.loads(lines[-1]) if lines else {}
    except json.JSONDecodeError as error:
        data = {"error": f"Invalid test evidence: {error}", "returncode": 2}
    return data, raw, elapsed


def discover(env: Any, *, python: str = "python", runner: str = "auto", timeout: float = 60) -> dict:
    """Collect only visible repository tests. A collection failure is never an empty success."""
    if runner not in {"auto", "pytest", "unittest"}:
        raise ValueError("runner must be auto, pytest or unittest")
    data, raw, elapsed = _invoke(env, {"mode": "discover", "runner": runner}, python, timeout)
    valid = bool(data) and raw.get("returncode") == 0 and data.get("returncode") == 0
    return {
        "status": "ok" if valid else "fallback" if data.get("candidates") else "discovery_error",
        "candidates": data.get("candidates", []),
        "runner": data.get("runner", runner),
        "python": python,
        "duration": elapsed,
        "returncode": data.get("returncode", raw.get("returncode")),
        "output": raw.get("output", ""),
        "error": data.get("error") or raw.get("exception_info", ""),
    }


def _mapping(value: Any) -> dict:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if is_dataclass(value):
        return asdict(value)
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "to_dict"):
        return value.to_dict()
    return {"nodes": value.nodes, "edges": value.edges}


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text).lower()))


def _distances(graph: Any, paths: set[str], symbols: set[str]) -> tuple[dict, dict]:
    graph = _mapping(graph)
    nodes = graph.get("nodes", [])
    nodes = [dict(value, id=key) for key, value in nodes.items()] if isinstance(nodes, dict) else nodes
    nodes = {str(node.get("id", node.get("name", ""))): node for node in nodes}
    adjacency = {key: set() for key in nodes}
    for edge in graph.get("edges", []):
        source, target = (
            (edge.get("source", edge.get("caller")), edge.get("target", edge.get("callee")))
            if isinstance(edge, dict)
            else edge[:2]
        )
        adjacency.setdefault(str(source), set()).add(str(target))
        adjacency.setdefault(str(target), set()).add(str(source))
    distance = {
        key: 0
        for key, node in nodes.items()
        if (not paths or node.get("path") in paths)
        and (not symbols or node.get("symbol", node.get("name")) in symbols or key in symbols)
        and (paths or symbols)
    }
    queue = deque(distance)
    while queue:
        node = queue.popleft()
        for neighbor in adjacency.get(node, set()):
            if neighbor not in distance:
                distance[neighbor] = distance[node] + 1
                queue.append(neighbor)
    return distance, nodes


def select(issue: dict, graph: Any, patch: str | dict, history: dict, budget: dict) -> dict:
    """Score 0.45*D + 0.25*R + 0.2*H - 0.1*normalized_cost and allocate tiers.

    D is diff/callgraph proximity; R is issue-token overlap; H is prior failure
    (0 or 1). No runner or test commands are guessed: candidates are mandatory.
    All limits are positive; max_tests may be zero to request an empty plan.
    """
    issue = _mapping(issue)
    if "candidates" not in budget:
        raise ValueError("budget.candidates is required; use discover(env)['candidates']")
    candidates = budget["candidates"]
    if isinstance(candidates, dict):
        if candidates.get("status") not in {"ok", "fallback"}:
            raise ValueError("cannot select from failed discovery")
        candidates = candidates["candidates"]
    max_tests, max_seconds = int(budget.get("max_tests", 10)), float(budget.get("max_seconds", 60))
    per_test = float(budget.get("timeout_per_test", 30))
    if (
        max_tests < 0
        or not math.isfinite(max_seconds)
        or max_seconds <= 0
        or not math.isfinite(per_test)
        or per_test <= 0
    ):
        raise ValueError("invalid test budget")
    paths, symbols = set(issue.get("paths", [])), set(issue.get("symbols", []))
    if isinstance(patch, str):
        changed_paths = set(re.findall(r"^(?:\+\+\+ b/|--- a/)(.+)$", patch, flags=re.MULTILINE))
        symbols.update(re.findall(r"^@@.*?@@.*?\b(?:def|class)\s+(\w+)", patch, flags=re.MULTILINE))
    else:
        changed_paths = set(patch.get("paths", []))
        symbols.update(patch.get("symbols", []))
    paths.update(changed_paths)
    modules = {
        Path(path).stem
        for path in changed_paths
        if Path(path).suffix == ".py"
        and Path(path).stem != "__init__"
        and not {"test", "tests"}.intersection(Path(path).parts)
    }
    raw = issue.get("raw_issue", "")
    behavior = "\n".join(str(issue.get(key, "")) for key in ("actual", "expected"))
    diagnostics = _tokens(" ".join(re.findall(r"\b[A-Z][0-9]{3,5}\s*:[^\n]*?\(([\w-]+)\)\s*$", behavior, re.M)))
    diagnostics.update(code.lower() for code in re.findall(r"\b[A-Z][0-9]{3,5}\b", behavior))
    options = {option.lower() for option in re.findall(r"(?<![\w-])--([a-z][a-z0-9-]+)", raw)}
    distance, nodes = _distances(graph, paths, symbols)
    tokens = _tokens(" ".join([issue.get("raw_issue", ""), *issue.get("keywords", []), *symbols]))
    ranked, seen = [], set()
    for item in candidates:
        item = {"id": item, "path": item.split("::")[0], "runner": "pytest"} if isinstance(item, str) else dict(item)
        test_id = item["id"]
        if test_id in seen:
            continue
        seen.add(test_id)
        if item.get("runner", "pytest") not in {"pytest", "unittest"}:
            raise ValueError("unsupported candidate runner")
        prior = history.get(test_id, {})
        cost = float(item.get("estimated_seconds", prior.get("duration", 1)))
        if not math.isfinite(cost) or cost <= 0:
            cost = 1.0
        exact = [key for key, node in nodes.items() if key == test_id or node.get("nodeid") == test_id]
        paired = [
            key
            for key, node in nodes.items()
            if node.get("path") == item.get("path")
            and (
                item.get("fallback")
                or (item.get("symbol") and node.get("symbol", node.get("name")) == item["symbol"].split("[")[0])
            )
        ]
        matches = [distance[key] for key in (exact or paired) if key in distance]
        direct = (
            item.get("path") in paths and (not symbols or item.get("symbol") in symbols or item.get("fallback"))
        ) or (not paths and item.get("symbol") in symbols)
        proximity = 1.0 if direct else 1 / (1 + min(matches)) if matches else 0.0
        words = _tokens(test_id + " " + item.get("symbol", ""))
        relevance = len(tokens & words) / max(1, len(tokens))
        test_module = re.sub(r"^(?:unit)?test_|_tests?$", "", Path(item.get("path", "")).stem)
        component = test_module in modules
        targeted = bool(diagnostics & words) or bool(_tokens(" ".join(options)) & words)
        bonus = 0.20 * targeted + 0.15 * component
        failed = float(bool(prior.get("failed", prior.get("status") in {"failed", "error"})))
        normalized_cost = min(cost / max_seconds, 1.0)
        ranked.append(
            item
            | {
                "runner": item.get("runner", "pytest"),
                "estimated_seconds": cost,
                "tier": "direct" if direct else "related" if proximity or relevance or bonus else "regression",
                "score": 0.45 * proximity + 0.25 * relevance + 0.2 * failed - 0.1 * normalized_cost + bonus,
                "components": {"D": proximity, "R": relevance, "H": failed, "cost": normalized_cost}
                | ({"diagnostic_or_option": targeted, "changed_module": component} if bonus else {}),
            }
        )
    if budget.get("ranked", True):
        ranked.sort(key=lambda item: (-item["score"], item["id"]))
    quotas = budget.get("tier_quotas", {"direct": 1, "related": 1, "regression": 1})
    chosen, estimated = [], 0.0

    families: set[str] = set()

    def add(item: dict, *, distinct: bool = False) -> bool:
        nonlocal estimated
        family = item["id"].split("[", 1)[0]
        if (
            item in chosen
            or (distinct and family in families)
            or len(chosen) >= max_tests
            or estimated + item["estimated_seconds"] > max_seconds
        ):
            return False
        chosen.append(item)
        families.add(family)
        estimated += item["estimated_seconds"]
        return True

    if budget.get("ranked", True):
        for tier in ("direct", "related", "regression"):
            quota = max(0, int(quotas.get(tier, 0)))
            for item in ranked:
                if not quota or len(chosen) >= max_tests:
                    break
                if item["tier"] == tier and add(item, distinct=True):
                    quota -= 1
        for item in ranked:
            add(item, distinct=True)
    for item in ranked:
        add(item)
    return {
        "tests": chosen,
        "ranked": ranked,
        "estimated_seconds": estimated,
        "max_seconds": max_seconds,
        "timeout_per_test": per_test,
        "python": budget.get("python", "python"),
        "evidence_dir": str(budget.get("evidence_dir", ".a7-testing")),
        "ranking_enabled": bool(budget.get("ranked", True)),
        "stop_after_failed_tier": bool(budget.get("stop_after_failed_tier", True)),
        "omitted": [row["id"] for row in ranked if row not in chosen],
        "discovery": {key: budget["candidates"].get(key) for key in ("status", "error", "output", "returncode")}
        if isinstance(budget["candidates"], dict)
        else None,
    }


def execute(plan: dict, env: Any, revision: str) -> dict:
    """Execute exact visible ids with an independent evidence directory per run."""
    label = re.sub(r"[^A-Za-z0-9_.-]", "_", str(revision))[:60] or "revision"
    directory = Path(plan["evidence_dir"]) / f"{label}-{uuid.uuid4().hex}"
    directory.mkdir(parents=True, exist_ok=False)
    # Short wall budgets need finer resolution than GetTickCount64 on Windows Python 3.11.
    start = time.perf_counter()
    exhausted = False
    results = {}
    tiers = {"direct": 0, "related": 1, "regression": 2}
    staged = plan.get("ranking_enabled", True)
    ordered = sorted(plan["tests"], key=lambda item: tiers[item["tier"]]) if staged else plan["tests"]
    for item in ordered:
        test_id = item["id"]
        tier = item.get("tier", "regression")
        blocking = sorted(
            {row["tier"] for row in results.values() if row["status"] != "passed" and tiers[row["tier"]] < tiers[tier]}
        )
        if staged and plan.get("stop_after_failed_tier", True) and blocking:
            results[test_id] = {
                "status": "blocked_by_failed_tier",
                "duration": 0,
                "tier": tier,
                "blocking_tiers": blocking,
            }
            continue
        remaining = plan["max_seconds"] - (time.perf_counter() - start)
        if exhausted or remaining <= 0:
            results[test_id] = {"status": "budget_exhausted", "duration": 0, "tier": tier}
            continue
        data, raw, elapsed = _invoke(
            env,
            {"mode": "run", "runner": item["runner"], "id": test_id},
            plan["python"],
            min(plan["timeout_per_test"], remaining),
        )
        log = directory / (hashlib.sha256(test_id.encode()).hexdigest()[:16] + ".log")
        log.write_text(str(raw.get("output", "")), encoding="utf-8")
        error = data.get("error") or raw.get("exception_info", "")
        timeout = raw.get("returncode") == 124 or "timeout" in (str(error) + str(raw.get("extra", {}))).lower()
        report = data.get("tests", {}).get(test_id, {})
        if item.get("fallback") and data.get("tests"):
            by_status = {row["status"]: row for row in data["tests"].values()}
            status = next(
                (key for key in ("error", "failed", "xpassed", "skipped", "xfailed") if key in by_status), "passed"
            )
            report = by_status.get(status, {"status": status})
        status = report.get("status", "no_result")
        if timeout:
            status = "timeout"
            # A command whose deadline was the entire remaining budget leaves no further slot.
            exhausted = remaining <= plan["timeout_per_test"]
        elif error or raw.get("returncode") != 0 or (data and data.get("returncode") not in {0, 1}):
            status = "error"
        elif data.get("returncode") == 1 and status not in {"failed", "error", "xpassed"}:
            status = "error"
        results[test_id] = {
            "status": status,
            "duration": elapsed,
            "returncode": raw.get("returncode"),
            "test_returncode": data.get("returncode"),
            "error": error,
            "log": str(log),
            "runner": item["runner"],
            "observed_tests": data.get("tests", {}),
            "tier": tier,
        }
        if diagnostic := report.get("diagnostic"):
            results[test_id]["diagnostic"] = diagnostic
    report = {
        "revision": revision,
        "tests": results,
        "duration": time.perf_counter() - start,
        "evidence_dir": str(directory),
        "complete": all(
            row["status"] in {"passed", "failed", "skipped", "xfailed", "xpassed"} for row in results.values()
        )
        and bool(results),
    }
    (directory / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (directory / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def compare(before: dict, after: dict) -> dict:
    """Count only observed passed/failed transitions, with missing evidence explicit."""
    before, after = before.get("tests", {}), after.get("tests", {})
    result = {
        key: []
        for key in (
            "fail_to_pass",
            "pass_to_pass",
            "pass_to_fail",
            "fail_to_fail",
            "inconclusive",
            "missing_before",
            "missing_after",
        )
    }
    names = {
        ("failed", "passed"): "fail_to_pass",
        ("passed", "passed"): "pass_to_pass",
        ("passed", "failed"): "pass_to_fail",
        ("failed", "failed"): "fail_to_fail",
    }
    for test_id in sorted(before.keys() | after.keys()):
        if test_id not in before:
            result["missing_before"].append(test_id)
        elif test_id not in after:
            result["missing_after"].append(test_id)
        else:
            result[names.get((before[test_id]["status"], after[test_id]["status"]), "inconclusive")].append(test_id)
    return result | {
        "counts": {key: len(value) for key, value in result.items()},
        "all_observed_pass": bool(after)
        and set(before) == set(after)
        and all(row["status"] in {"passed", "failed"} for row in before.values())
        and all(row["status"] == "passed" for row in after.values()),
    }
