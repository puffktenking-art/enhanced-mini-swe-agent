"""Select real, visible pytest nodes and run a fixed plan in an offline task container."""

import json
import re
import shlex
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

from minisweagent.enhanced.testing.core import discover, select
from minisweagent.environments.docker import DockerEnvironment

_MAX_TARGETS = 64
_LOG_LIMIT = 16_384
_NODE = re.compile(
    r"(?:\w[\w.-]*/)*(?:(?:unit)?tests?(?:_\w+)?|\w+_tests?)\.py"
    r"(?:::[A-Za-z_]\w*)*::test\w*(?:\[[\w.,: +@%=-]*\])?"
)


def _offline(env: DockerEnvironment) -> None:
    if not isinstance(env, DockerEnvironment):
        raise ValueError("Repository tests require a Docker task container")
    args = [s for s in env.config.run_args if s.startswith(("--network", "--net=")) or s == "--net"]
    if args != ["--network=none"]:
        raise ValueError("Repository tests require --network=none")


def _valid(node: str) -> bool:
    return len(node) <= 384 and _NODE.fullmatch(node) is not None


def _words(text: str) -> set[str]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return set(re.findall(r"[a-z][a-z0-9]{2,}", text.lower()))


def _focused(env: DockerEnvironment, issue: str, patch: str) -> list[dict]:
    """Try a few relevant tracked files if an unrelated import killed global collection."""
    modules = _words(" ".join(re.findall(r"^\+\+\+ b/(?:.*/)?([^/]+)\.py$", patch, re.M)))
    topics = _words(issue.strip().partition("\n")[0])
    inventory = env.execute({"command": "git ls-files --stage -- '*.py'"}, timeout=10)
    if inventory["returncode"]:
        return []
    ranked = []
    for line in inventory["output"].splitlines():
        mode, _, path = line.partition("\t")
        if mode.startswith("100") and _valid(path + "::test_item"):
            words = _words(Path(path).stem) - {"test", "tests", "unittest"}
            score = 2 * len(words & modules) + len(words & topics)
            if score:
                ranked.append((-score, path))
    if not ranked:
        return []
    paths = [path for _, path in sorted(ranked)[:4]]
    args = ["python", "-m", "pytest", "-q", "-o", "addopts=", "--collect-only", "--continue-on-collection-errors"]
    result = env.execute({"command": shlex.join(args + paths)}, timeout=25)
    return [
        {"id": line, "path": line.split("::")[0]}
        for line in result["output"].splitlines()
        if _valid(line) and line.split("::")[0] in paths
    ]


def _rank(issue: str, patch: str, candidates: list[dict], limit: int) -> list[str]:
    nodes = [c for c in candidates if not c.get("fallback") and _valid(c["id"])]
    plan = select({"raw_issue": issue, "actual": issue}, {}, patch, {}, {"candidates": nodes, "max_tests": limit})
    names = _words(" ".join(re.findall(r"\b\w+(?=\()|(?<=\x60)\w+(?=\x60)", issue)))
    names.update(_words(" ".join(re.findall(r"^@@.*?@@.*?\b(?:def|class)\s+(\w+)", patch, re.M))))
    title = _words(issue.strip().partition("\n")[0])
    codes = {code.lower() for code in re.findall(r"\b[A-Z]\d{3,5}\b", issue)}

    def priority(item: dict) -> tuple[bool, float]:
        words = _words(item["id"].partition("[")[0])
        diagnostic = bool(codes & _words(item["id"]))
        return diagnostic, item["score"] + 0.25 * len(words & names) + 0.1 * len(words & title)

    ranked = sorted(plan["ranked"], key=priority, reverse=True)
    # Keep diagnostic-specific parameter cases ahead of unrelated test functions.
    chosen = []
    for diagnostic in (True, False):
        ids = [item["id"] for item in ranked if priority(item)[0] == diagnostic]
        families: dict[str, str] = {}
        for node in ids:
            families.setdefault(node.partition("[")[0], node)
        chosen.extend(families.values())
        chosen.extend(ids)
    return list(dict.fromkeys(chosen))[:limit]


def select_targets(env: DockerEnvironment, issue: str, patch: str, limit: int = 12) -> list[str]:
    """Collect on the clean revision only. Partial discovery is usable, file guesses are not."""
    _offline(env)
    if not 0 <= limit <= _MAX_TARGETS:
        raise ValueError("Invalid test limit")
    if not limit:
        return []
    discovery = discover(env, runner="pytest", timeout=35)
    targets = _rank(issue, patch, discovery["candidates"], limit)
    return targets or _rank(issue, patch, _focused(env, issue, patch), limit)


# Pytest aborts a whole command if one explicit node disappears. Filter collected
# items instead, and attach a stable index for JUnit even with parametrized IDs.
_RUN = r"""
import json, pathlib, sys, tempfile
import pytest

nodes, key = json.loads(sys.argv[1])
wanted = {node: str(i) for i, node in enumerate(nodes)}
files = sorted({node.split("::", 1)[0] for node in nodes})
paths = [f for f in files if pathlib.Path(f).is_file() and pathlib.Path(f).resolve() == pathlib.Path.cwd() / f]
if not paths:
    sys.exit(5)

class Plan:
    def pytest_collection_modifyitems(self, items):
        items[:] = [item for item in items if item.nodeid in wanted]
        for item in items:
            item.user_properties.append((key, wanted[item.nodeid]))

with tempfile.TemporaryDirectory() as d:
    report = pathlib.Path(d) / "results.xml"
    code = pytest.main(["-q", "-o", "addopts=", "--tb=short", "--disable-warnings",
                        "--continue-on-collection-errors", "--junitxml=" + str(report)] + paths, plugins=[Plan()])
    if report.is_file() and report.stat().st_size <= 2_000_000:
        print("\n" + key + report.read_text(encoding="utf-8"))
    sys.exit(int(code))
"""


def _statuses(nodes: list[str], key: str, xml: str) -> dict[str, str]:
    result = dict.fromkeys(nodes, "error")
    if not xml or "<!" in xml:
        return result
    try:
        tree = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return result
    seen = set()
    for case in tree.iter("testcase"):
        props = case.findall(f"./properties/property[@name='{key}']")
        if len(props) != 1:
            continue
        index = props[0].get("value", "")
        if not re.fullmatch(r"\d{1,2}", index) or int(index) >= len(nodes):
            continue
        node = nodes[int(index)]
        if node in seen or case.find("error") is not None:
            result[node] = "error"
        elif case.find("failure") is not None:
            result[node] = "failed"
        elif case.find("skipped") is not None:
            result[node] = "skipped"
        else:
            result[node] = "passed"
        seen.add(node)
    return result


def run_targets(env: DockerEnvironment, targets: list[str], out: Path) -> dict[str, str]:
    """Run a fixed plan, leaving missing or uncollected targets explicitly unverified."""
    _offline(env)
    if len(targets) > _MAX_TARGETS or len(set(targets)) != len(targets) or not all(map(_valid, targets)):
        raise ValueError("Expected unique relative pytest node IDs")
    out.mkdir(exist_ok=True, parents=True)
    if (out / "pytest.log").exists() or (out / "repository.json").exists():
        raise FileExistsError("Refusing to replace existing test evidence")
    marker = "A9_" + uuid4().hex
    if targets:
        command = shlex.join(["python", "-c", _RUN, json.dumps([targets, marker])])
        raw = env.execute({"command": command}, timeout=60)
    else:
        raw = {"returncode": 5, "output": "No collected targets"}
    log, _, xml = raw["output"].partition("\n" + marker)
    if raw["returncode"] not in (0, 1):
        xml = ""
    statuses = _statuses(targets, marker, xml)
    encoded = log.encode("utf-8")
    metadata = {"returncode": raw["returncode"], "tests": statuses, "log_truncated": len(encoded) > _LOG_LIMIT}
    with (out / "pytest.log").open("x", encoding="utf-8", newline="") as stream:
        stream.write(encoded[-_LOG_LIMIT:].decode("utf-8", errors="ignore"))
    with (out / "repository.json").open("x", encoding="utf-8") as stream:
        json.dump(metadata, stream, indent=2)
    return statuses
