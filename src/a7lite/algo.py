"""Domain-agnostic algorithmic upgrades: persistent container, unlimited observation,
safe search backoff, automated repository regression testing, and pre-submit reasoning review.
"""
from __future__ import annotations

import ast
import base64
import inspect
import json
import os
import re
import shlex
import subprocess
import time
import uuid
from pathlib import Path, PurePosixPath

from .isolation import DEFAULT_DATA, GIT_MOUNT, bootstrap
from .retrieval import grep, words
from .verification_lite.control_selection import affected, public_catalog
from .verification_lite.lean_checks import PROBE_WRAPPER, pytest_command, shorten_output
from .workspace import digest, is_test

ASSERTIONS_PASSED = "A7_PROBE_ASSERTIONS_PASSED"
MAX_PATCH_BYTES = 50000


def _django_test_command(body):
    """Convert pytest-style tests/... target to Django's tests/runtests.py invocation."""
    cmd = pytest_command(body)
    marker = " -- "
    head, _, tail = cmd.partition(marker)
    target = shlex.split(tail)[0]
    path, *rest = target.split("::")
    clean_path = path.removeprefix("tests/").removesuffix(".py").replace("/", ".")
    label = ".".join([clean_path, *rest]) if rest else clean_path
    k_match = re.search(r" -k (\S+(?: '[^']*')?)", head)
    k_part = f" -k {k_match.group(1)}" if k_match else ""
    return f"python tests/runtests.py --parallel 1{k_part} {shlex.quote(label)}"


def algo_command(kind, body, *, django=False):
    """Build container command for unlimited inspect, probe assertions, or repository pytest."""
    if not isinstance(body, str) or not 0 < len(body) <= 4000:
        raise ValueError("Expected a short Python snippet or pytest target")
    if kind == "inspect":
        try:
            ast.parse(body)
        except SyntaxError as exc:
            raise ValueError(f"Inspect syntax error on line {exc.lineno}") from None
        encoded = base64.b64encode(body.encode()).decode()
        return (
            f"printf %s {encoded} | base64 -d > /tmp/a7_inspect.py\n"
            "python /tmp/a7_inspect.py"
        )
    if kind == "probe":
        try:
            tree = ast.parse(body)
        except SyntaxError as exc:
            raise ValueError(f"Probe syntax error on line {exc.lineno}") from None
        if not any(isinstance(n, ast.Assert) for n in ast.walk(tree)):
            raise ValueError("Include at least one assert on observable behavior")
        encoded = base64.b64encode(body.encode()).decode()
        wrapper = base64.b64encode(PROBE_WRAPPER.encode()).decode()
        return (
            f"printf %s {encoded} | base64 -d > /tmp/a7_probe.py\n"
            f"python -c \"import base64; exec(base64.b64decode('{wrapper}').decode())\""
        )
    if kind == "pytest":
        return _django_test_command(body) if django else pytest_command(body)
    raise ValueError("Unsupported check kind")


def _parse_output(kind, returncode, out):
    if kind == "inspect":
        return {
            "status": "pass" if returncode == 0 else "fail",
            "output": out[-4000:],
            "returncode": returncode,
        }
    status = "unknown"
    if returncode == 0 and kind == "probe":
        if out.rstrip().endswith("\n" + ASSERTIONS_PASSED) or out.strip() == ASSERTIONS_PASSED:
            out = out.rstrip().removesuffix(ASSERTIONS_PASSED).rstrip()
            status = "pass"
        else:
            out += "\nNo observable assertion passed, or a failed assertion was caught. Check the probe."
    elif returncode == 0 and kind == "pytest" and (
        re.search(r"\b[1-9]\d* passed\b", out)
        or (re.search(r"\bRan [1-9]\d* tests?\b", out) and re.search(r"(?m)^OK\b", out))
    ):
        status = "pass"
    elif returncode == 1 and not re.search(
        r"(ModuleNotFoundError|ImportError|SyntaxError|FileNotFoundError|PermissionError|NameError|ConnectionError|ERROR collecting)",
        out,
    ):
        if (kind == "probe" and "Traceback " in out) or (
            kind == "pytest" and (
                re.search(r"\b[1-9]\d* failed\b", out)
                or re.search(r"(?m)^FAILED\s*\(", out)
            )
        ):
            status = "fail"
    return {"status": status, "output": out[-2400:], "returncode": returncode}


class PersistentRunner:
    """Keep one isolated networkless Docker container per task for fast observation and checks."""

    supports_inspect = True

    def __init__(self, data=DEFAULT_DATA):
        self.data = Path(data)
        self.container_id = None
        self.task_key = None

    def _docker(self):
        return ["wsl.exe", "-d", "docker-d", "--", "docker"] if os.name == "nt" else ["docker"]

    def _ensure_started(self, task):
        key = (task["instance_id"], task["base_commit"], task["tree"])
        if self.container_id and self.task_key == key:
            return
        self.close()
        name = "a7algo-" + uuid.uuid4().hex
        docker = self._docker()
        argv = docker + [
            "run", "-d", "--rm", "--pull=never", "--network=none", "--name", name,
            "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--memory=3g", "--pids-limit=256", "--cpus=2", *GIT_MOUNT, "-w", "/testbed",
            task["image"], "sleep", "3600",
        ]
        started = subprocess.run(argv, capture_output=True, timeout=60)
        if started.returncode != 0:
            raise RuntimeError("Docker container start failed: " + started.stderr.decode("utf-8", "replace")[-400:])
        self.container_id = name
        self.task_key = key
        init = (
            "set -eo pipefail\n"
            "export PATH=/opt/miniconda3/envs/testbed/bin:/opt/miniconda3/bin:$PATH\n"
            "export PYTHONDONTWRITEBYTECODE=1\n"
            "export PYTHONPATH=/testbed:/testbed/src\n"
            + bootstrap(task, self.data)
        )
        boot = subprocess.run(
            docker + ["exec", "-i", name, "bash", "-s"],
            input=init.encode(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60,
        )
        out = boot.stdout.decode("utf-8", "replace").replace("\x00", "")
        if boot.returncode != 0 or "A7_TREE_ISOLATED\n" not in out:
            self.close()
            raise RuntimeError("Docker workspace bootstrap failed: " + out[-500:])

    def __call__(self, task, patch, kind, body, seconds=45):
        if len(patch.encode()) > MAX_PATCH_BYTES:
            raise RuntimeError("Patch exceeds limit")
        is_django = bool(task.get("django") or task.get("repo", "").lower().endswith("/django"))
        cmd = algo_command(kind, body, django=is_django)
        self._ensure_started(task)
        # Never use `git clean -x`: prebuilt C extensions (.so), _version.py, and build/ dirs are gitignored.
        script = (
            "set -e\n"
            "cd /testbed\n"
            "export PATH=/opt/miniconda3/envs/testbed/bin:/opt/miniconda3/bin:$PATH\n"
            "export PYTHONDONTWRITEBYTECODE=1\n"
            "export PYTHONPATH=/testbed:/testbed/src\n"
            "git reset -q --hard HEAD\n"
            "(git clean -fd -q 2>/dev/null || true)\n"
            "git diff --quiet HEAD --\n"
        )
        if patch:
            script += "printf %s " + base64.b64encode(patch.encode()).decode() + " | base64 -d | git apply -\n"
        script += "echo A7_CHECK_BEGIN\n" + cmd + "\n"
        out, returncode, timed_out = self._exec_capture(script, seconds)
        if timed_out:
            return {"status": "unknown", "output": "Container timeout"}
        if "A7_CHECK_BEGIN\n" not in out and self._container_gone(out):
            # The --rm helper can vanish on a daemon hiccup or OOM; the script
            # resets and reapplies the patch, so one clean restart is safe.
            self.close()
            self._ensure_started(task)
            out, returncode, timed_out = self._exec_capture(script, seconds)
            if timed_out:
                return {"status": "unknown", "output": "Container timeout"}
        if "A7_CHECK_BEGIN\n" not in out:
            raise RuntimeError("Docker exec failed: " + out[-500:])
        return _parse_output(kind, returncode, out.partition("A7_CHECK_BEGIN\n")[-1])

    def _exec_capture(self, script, seconds):
        docker = self._docker()
        try:
            proc = subprocess.run(
                docker + ["exec", "-i", self.container_id, "timeout", "-k", "2", str(seconds), "bash", "-s"],
                input=script.encode(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=seconds + 15,
            )
        except subprocess.TimeoutExpired:
            return "", -1, True
        out = proc.stdout.decode("utf-8", "replace").replace("\x00", "")
        return out, proc.returncode, False

    @staticmethod
    def _container_gone(out):
        return re.search(
            r"No such container|is not running|cannot connect to the Docker daemon",
            out or "", re.I,
        ) is not None

    def close(self):
        if self.container_id:
            try:
                subprocess.run(self._docker() + ["rm", "-f", self.container_id], capture_output=True, timeout=15)
            except (OSError, subprocess.SubprocessError):
                pass
            self.container_id = None
            self.task_key = None


# ---- Safe Non-Regex Search Backoff & Nearby Test Context ----

def literal_groups(query):
    """Parse common A|B or A.*B patterns safely without running regex over repo text."""
    if not 0 < len(query) <= 280:
        return ()
    s = query.casefold().replace(r"\|", "|").replace(r"\b", "").replace(r"\s+", " ")
    for c in "()[]":
        s = s.replace("\\" + c, c)
    out = []
    for term in s.split("|")[:8]:
        parts = [p.replace(r"\.", ".") for p in term.strip().split(".*") if p]
        if 1 <= len(parts) <= 5 and any(len(p.strip()) >= 2 for p in parts):
            out.append(parts)
    return out


def ordered_match(line, parts):
    cursor = 0
    for word in parts:
        pos = line.find(word, cursor)
        if pos < 0:
            return False
        cursor = pos + len(word)
    return True


def path_matches(files, query, tests=None):
    clean = query.strip().replace("\\", "/").removeprefix("/testbed/").removeprefix("./").casefold()
    if not 2 <= len(clean) <= 140 or not re.fullmatch(r"[\w./-]+", clean) or ".." in clean:
        return []
    hits = [path for path in files if clean in path.casefold() and (tests is None or tests == is_test(path))]
    def rank(path):
        name = path.rpartition("/")[-1].casefold()
        return (name != clean, name.rsplit(".", 1)[0] != clean, not path.casefold().endswith(clean), len(path), path)
    return sorted(hits, key=rank)[:4]


def flexible_search(files, query, tests):
    """Exact grep first, backing off to bounded ordered literals and path matches."""
    hits = grep(files, query, tests)
    if not hits:
        groups = literal_groups(query)
        if groups and groups != [[query.casefold()]]:
            for path, text in files.items():
                if is_test(path) != tests:
                    continue
                content = text.casefold()
                possible = [g for g in groups if all(p in content for p in g)]
                if not possible:
                    continue
                n_path = 0
                for n, line in enumerate(text.splitlines(), 1):
                    lowered = line[:8192].casefold()
                    if any(ordered_match(lowered, g) for g in possible):
                        hits.append({"path": path, "line": n, "text": line.strip()[:150]})
                        n_path += 1
                        if len(hits) == 12 or n_path == 3:
                            break
                if len(hits) == 12:
                    break
    paths = path_matches(files, query, tests)
    header = [{"path": p} for p in paths]
    body = [h for h in hits if "line" in h or h["path"] not in paths]
    return (header + body)[:14]


def nearby_test_nodes(index, path, line, title, limit=2):
    """Find up to `limit` pre-existing repository test nodes referencing the edited symbol."""
    if not index:
        return []
    owners = [
        row for row, *_ in index.entries
        if row["path"] == path and row["symbol"] != "<module>" and row["start"] <= line <= row["end"]
    ]
    if not owners:
        return []
    owner = min(owners, key=lambda row: row["end"] - row["start"])
    names = [n for n in owner["symbol"].split(".") if len(n.strip("_")) > 2
             and n not in {"__init__", "__call__", "main", "get", "set", "run", "load", "read", "write"}]
    if not names:
        return []
    topic = set(words(title)) - {"the", "not", "with", "from", "test", "and", "should"}
    found = []
    for info, tokens, size, calls in index.entries:
        name, dest = info["symbol"], info["path"]
        if not is_test(dest) or not name.split(".")[-1].startswith("test_"):
            continue
        if not re.fullmatch(r"[\w./-]+\.py", dest) or ".." in dest or dest.startswith(("/", ".", "-")):
            continue
        node = "::".join((dest, *name.split(".")))
        if len(node) > 160 or name.count(".") > 1:
            continue
        hits = sum(1 for n in names if n.lower() in tokens or n in calls)
        if not hits:
            continue
        rank = (names[-1] in calls, hits, names[-1].lower() in name.lower(),
                len(topic.intersection(words(name))), -size)
        found.append((rank, node))
    return [node for _, node in sorted(found, reverse=True)[:limit]]


def test_excerpt(index, files, address):
    path, _, rest = address.partition("::")
    if path not in files or not is_test(path) or not rest:
        return None
    symbol = rest.replace("::", ".")
    info = next((q for q, *_ in index.entries if q["path"] == path and q["symbol"] == symbol), None)
    if info is None:
        return None
    lines = files[path].splitlines()
    begin, end = info["start"] - 1, min(info["end"], len(lines))
    focus = next((i for i in range(begin, end) if re.search(
        r"\bassert\b|\.assert[A-Z]|pytest\.(?:raises|warns)|\bassert_[a-z]", lines[i])), begin)
    left = max(begin, focus - 3)
    text = "\n".join(lines[left:min(end, focus + 4)])
    return {"line": left + 1, "example": text[:550]}


# ---- Automated Module-Level Repository Regression Testing ----

def select_regression_targets(files, base_files, patch, index, issue, *, limit=5):
    """Select relevant pre-existing repo test nodes/files covering edited modules & symbols."""
    risks = affected(files, patch)
    if not risks:
        return []
    catalog = public_catalog(index)
    selected = []
    seen = set()

    # 1. Symbol-level matches using existing dependency/call/branch signals
    for risk in risks:
        module = PurePosixPath(risk["path"]).stem
        api = risk["api"].lstrip("_")
        scored = []
        for info, bag, _length, calls in catalog:
            tpath, tsym = info["path"], info["symbol"]
            if (tpath.endswith("conftest.py") or not re.fullmatch(r"[\w./-]+\.py", tpath)
                    or ".." in tpath or tpath.startswith(("-", "/", "."))):
                continue
            node = "::".join((tpath, *tsym.split(".")))
            if node in seen or len(node) > 160:
                continue
            direct = risk["api"] in calls or api in words(tsym)
            nearby = PurePosixPath(tpath).stem.removeprefix("test_").removeprefix("unittest_") == module
            overlap = len(risk["signals"] & bag.keys())
            if not (direct or (nearby and overlap)):
                continue
            scored.append(((bool(direct), bool(nearby), overlap), node))
        for _, node in sorted(scored, reverse=True):
            selected.append(node)
            seen.add(node)
            if len(selected) >= limit:
                return selected

    # 2. Fallback: module-level test files importing or matching edited stems (skip conftest.py)
    edited_stems = {PurePosixPath(r["path"]).stem for r in risks if PurePosixPath(r["path"]).stem != "__init__"}
    file_candidates = []
    for path, content in base_files.items():
        if not is_test(path) or not path.endswith(".py") or path.endswith("conftest.py") or path in seen:
            continue
        tstem = PurePosixPath(path).stem.removeprefix("test_").removeprefix("unittest_")
        name_hit = tstem in edited_stems
        import_hits = sum(1 for stem in edited_stems if re.search(rf"\b{re.escape(stem)}\b", content[:8000]))
        if name_hit or import_hits:
            file_candidates.append(((name_hit, import_hits, -len(path)), path))
    for _, path in sorted(file_candidates, reverse=True):
        selected.append(path)
        seen.add(path)
        if len(selected) >= min(limit, 2) and not any("::" in s for s in selected):
            break
        if len(selected) >= limit:
            break
    return selected


def run_repo_regressions(task, files, base_files, patch, index, runner, base_cache, deadline, *, limit=5):
    """Run relevant existing repo tests before and after patch; return only new regressions."""
    targets = select_regression_targets(files, base_files, patch, index, task["problem_statement"], limit=limit)
    passed = 0
    base_nonpass = []
    regressions = []
    run_task = {**task, "django": True} if "tests/runtests.py" in base_files and not task.get("django") else task
    for target in targets:
        room = int(deadline - time.monotonic()) - 10
        if room < 10:
            break
        if target not in base_cache:
            base_cache[target] = runner(run_task, "", "pytest", target, min(room, 45))
        base_res = base_cache[target]
        if base_res.get("status") != "pass":
            base_nonpass.append({"target": target, "status": base_res.get("status", "unknown")})
            continue
        room = int(deadline - time.monotonic()) - 10
        if room < 10:
            break
        cand_res = runner(run_task, patch, "pytest", target, min(room, 45))
        if cand_res.get("status") == "pass":
            passed += 1
        elif cand_res.get("status") == "fail":
            regressions.append({
                "target": target,
                "output": shorten_output(cand_res.get("output", ""), 1400),
            })
    return {"targets": targets, "passed": passed, "base_nonpass": base_nonpass, "regressions": regressions}


# ---- Single-Shot System-2 Pre-Submit Reasoning Review ----

REVIEW_SYSTEM = """You are a senior code reviewer performing one critical pre-submit audit.
Compare the issue description, the unified diff patch, local checks, and repo regression results.
Carefully audit:
1. Completeness: Did the patch fix all sibling methods, code paths, or callers mentioned/implied by the issue?
2. Edge types & compatibility: Could bytes vs str, None/empty inputs, subclasses, or non-default options break callers?
3. Regression risk: If repo regressions passed == 0 or control_passed == 0, scrutinize invariant safety even more strictly.
Respond ONLY with valid JSON: {"verdict": "PASS" | "NEEDS_FIX", "reason": "<concise 1-2 sentences>"}.
Return NEEDS_FIX if you find a concrete, high-confidence defect or uncovered sibling path in the diff."""


def parse_review_json(text):
    raw = (text or "").strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if m:
        raw = m.group(0)
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict) and obj.get("verdict") in {"PASS", "NEEDS_FIX"}:
            return obj["verdict"], str(obj.get("reason", ""))[:400]
    except ValueError:
        pass
    return "PASS", ""


def run_submit_review(model, cfg, issue, patch, evidence_summary, regress_summary, seconds):
    """Run one standalone tool-free reasoning review query before finalizing submission."""
    if model is None or seconds < 15:
        return "PASS", ""
    user_content = (
        f"Issue:\n{issue[:5000]}\n\n"
        f"Patch:\n{patch[:8000]}\n\n"
        f"Local checks: {json.dumps(evidence_summary, ensure_ascii=False)}\n"
        f"Repo regressions checked: {json.dumps(regress_summary, ensure_ascii=False)}"
    )
    messages = [
        {"role": "system", "content": REVIEW_SYSTEM},
        {"role": "user", "content": user_content},
    ]
    review_model = cfg.get("review_model") or None
    kwargs = {"model_override": review_model, "thinking": True}
    params = inspect.signature(model.query).parameters
    if "enforce_thinking" in params:
        kwargs["enforce_thinking"] = True
    if "max_tokens_override" in params:
        kwargs["max_tokens_override"] = min(int(cfg.get("max_output", 2048)), 2048)
    reply = model.query(messages, None, min(seconds, 60), **kwargs)
    return parse_review_json(reply.get("content", ""))
