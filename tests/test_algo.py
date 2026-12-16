"""Offline unit tests for OpenCode Go configuration, generalization fixes, and algo upgrades."""
import json
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from a7lite.agent import Agent
from a7lite.algo import (
    PersistentRunner,
    algo_command,
    flexible_search,
    parse_review_json,
    select_regression_targets,
)
from a7lite.deepseek import Flash
from a7lite.features import resolve
from a7lite.issue.brief import brief
from a7lite.issue.parser import parse as parse_issue
from a7lite.responses import (
    OPENCODE_PLACEHOLDER,
    SOPHNET_PLACEHOLDER,
    configure,
    read_opencode_key,
    read_sophnet_key,
    resolve_auto_model,
)
from scripts.run_mini_dev import BASH_TOOL, DeepSeekMiniModel


def test_opencode_configure_and_chat_wire(monkeypatch, tmp_path):
    cfg = {"model": "deepseek-flash", "temperature": 0.0, "max_output": 3072,
           "peak": [2.0, 0.04, 8.0], "off_peak": [1.0, 0.02, 4.0]}
    configure(ROOT, cfg, "opencode")
    assert cfg["api_profile"] == "opencode"
    assert cfg["wire_api"] == "chat"
    assert cfg["api_base"] == "https://opencode.ai/zen/go/v1"

    # Key reader validates placeholder and env var fallback
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    fake_root = tmp_path / "repo"
    (fake_root / "config" / "opencode-go").mkdir(parents=True)
    (fake_root / "config" / "opencode-go" / "opencode.key").write_text(OPENCODE_PLACEHOLDER, encoding="utf-8")
    with pytest.raises(ValueError, match="OpenCode Go API key"):
        read_opencode_key(fake_root / "sub")

    monkeypatch.setenv("OPENCODE_API_KEY", "ocg-test-secret-key")
    assert read_opencode_key(fake_root / "sub") == "ocg-test-secret-key"

    # Transport checks Chat Completions endpoint, temperature=0, no DeepSeek-only thinking field
    seen = []

    def respond(req):
        assert str(req.url) == "https://opencode.ai/zen/go/v1/chat/completions"
        data = json.loads(req.content)
        seen.append(data)
        return httpx.Response(200, json={
            "model": cfg["model"],
            "usage": {"prompt_tokens": 50, "completion_tokens": 10},
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}],
        })

    transport = httpx.MockTransport(respond)
    model = Flash("ocg-test-secret-key", cfg, 1.0, lambda *a, **k: None, transport=transport)
    try:
        out = model.query([{"role": "user", "content": "hi"}], None, 30, thinking=True)
        assert out["content"] == "OK"
    finally:
        model.close()
    assert seen[0]["temperature"] == 0.0
    assert "thinking" not in seen[0]
    assert "tools" not in seen[0]

    mini = DeepSeekMiniModel("ocg-test-secret-key", cfg, 1.0, "{{output}}", "{{error}}", transport=transport)
    try:
        assert mini.wire is None and mini.wire_api == "chat"
        with pytest.raises(Exception):
            mini.query([{"role": "user", "content": "hi"}])
    finally:
        mini.close()
    assert seen[1]["temperature"] == 0.0 and "thinking" not in seen[1] and seen[1]["tools"] == [BASH_TOOL]


def test_sophnet_configure_auto_model_and_chat_wire(monkeypatch, tmp_path):
    cfg = {"model": "deepseek-flash", "temperature": 0.0, "max_output": 3072,
           "peak": [2.0, 0.04, 8.0], "off_peak": [1.0, 0.02, 4.0]}
    configure(ROOT, cfg, "sophnet")
    assert cfg["api_profile"] == "sophnet"
    assert cfg["wire_api"] == "chat"
    assert cfg["api_base"] == "https://www.sophnet.com/api/open-apis/v1"
    assert cfg["model"] == "auto"
    assert cfg["model_family"] == "deepseek"

    monkeypatch.delenv("SOPHNET_API_KEY", raising=False)
    fake_root = tmp_path / "repo"
    (fake_root / "config" / "sophnet").mkdir(parents=True)
    (fake_root / "config" / "sophnet" / "sophnet.key").write_text(SOPHNET_PLACEHOLDER, encoding="utf-8")
    with pytest.raises(ValueError, match="SophNet API key"):
        read_sophnet_key(fake_root / "sub")

    monkeypatch.setenv("SOPHNET_API_KEY", "sn-test-secret-key")
    assert read_sophnet_key(fake_root / "sub") == "sn-test-secret-key"

    def respond(req):
        if str(req.url) == "https://www.sophnet.com/api/open-apis/v1/models":
            return httpx.Response(200, json={"data": [
                {"id": "bge-m3-embedding"},
                {"id": "Qwen2.5-VL-72B"},
                {"id": "DeepSeek-R1"},
                {"id": "DeepSeek-V3-0324"},
                {"id": "Qwen2.5-72B-Instruct"},
            ]})
        assert str(req.url) == "https://www.sophnet.com/api/open-apis/v1/chat/completions"
        data = json.loads(req.content)
        return httpx.Response(200, json={
            "model": data["model"],
            "usage": {"prompt_tokens": 30, "completion_tokens": 5},
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}],
        })

    transport = httpx.MockTransport(respond)
    chosen, models = resolve_auto_model(cfg, "sn-test-secret-key", transport=transport)
    assert chosen == "DeepSeek-V3-0324" and cfg["model"] == "DeepSeek-V3-0324"
    assert "DeepSeek-V3-0324" in models

    model = Flash("sn-test-secret-key", cfg, 1.0, lambda *a, **k: None, transport=transport)
    try:
        out = model.query([{"role": "user", "content": "hi"}], None, 30)
        assert out["content"] == "OK"
    finally:
        model.close()


def test_brief_has_no_dev_overfit_prompts_and_read_is_not_middle_clipped(tmp_path):
    for stmt in (
        "Raises FutureWarning in log output\nActual: FutureWarning: deprecated",
        "Make PersonName iterable\nExpected: should be iterable",
        "Fails to load file src/x.py\nActual: FileNotFoundError: missing path",
    ):
        note = brief(parse_issue(stmt))
        assert "exhaustion and repeated use" not in note
        assert "Trace the first wrong path" not in note
        assert "Trigger fires" not in note and "retained diagnostics" not in note

    long_lines = "\n".join(f"line_{i} = '{'x' * 70}'" for i in range(1, 95))
    assert len(long_lines) > 6500
    seen_payloads = []

    class StubModel:
        calls = 0

        def query(self, messages, tools, seconds, **_kw):
            self.calls += 1
            if self.calls == 1:
                return {"role": "assistant", "tool_calls": [{
                    "id": "r1", "function": {"name": "read", "arguments": json.dumps({"path": "mod.py", "start": 1, "count": 94})}
                }]}
            seen_payloads.append(messages[-1]["content"])
            return {"role": "assistant", "content": "done"}

    agent = Agent(
        {"repo": "mod", "problem_statement": "Fix mod"},
        {"mod.py": long_lines + "\n", "tests/test_mod.py": "def test_m(): assert True\n"},
        {"seconds": 90, "max_checks": 8, "max_steps": 5},
        "full",
        StubModel(),
        tmp_path,
        lambda *a, **k: None,
        variant="v2-diff",
        enable="manual,behavior,p21,a_lite,algo",
    )
    agent.run()
    assert seen_payloads and "...[clipped]..." not in seen_payloads[0]
    assert "50: line_50 =" in seen_payloads[0]


def test_algo_inspect_search_backoff_regression_and_review(tmp_path):
    enabled = resolve("v2-diff", "full", "manual,behavior,p21,a_lite,algo")
    assert "algo" in enabled and "lean" not in enabled

    assert "python /tmp/a7_inspect.py" in algo_command("inspect", "print(1 + 2)")
    with pytest.raises(ValueError):
        algo_command("inspect", "def broken(:")
    cmd = algo_command("probe", "with open('/dev/null') as f:\n    assert len(str(f)) > 0")
    assert "a7_probe.py" in cmd
    assert "-k foo" in algo_command("pytest", "tests/test_pkg.py -k foo")

    files = {
        "pkg/core.py": "def compute(x):\n    return x\n\ndef helper(x):\n    return x * 2\n",
        "tests/test_core.py": "from pkg.core import compute\n\ndef test_compute_basic():\n    assert compute(2) == 2\n",
        "tests/test_other.py": "def test_unrelated():\n    assert 1 == 1\n",
    }
    hits = flexible_search(files, "nonexistent_x|compute", tests=False)
    assert any(h["path"] == "pkg/core.py" and h.get("line") == 1 for h in hits)

    calls = []

    def runner(task, patch, kind, body, seconds=45):
        calls.append((kind, body, bool(patch)))
        if kind == "inspect":
            return {"status": "pass", "returncode": 0, "output": "observed_val=42"}
        if kind == "pytest" and "test_core.py" in body:
            # Passes on base, fails after bad patch -> automated regression catches it
            ok = (not patch) or ("return x + 10" not in patch)
            return {"status": "pass" if ok else "fail", "returncode": 0 if ok else 1, "output": "E assert 12 == 2"}
        return {"status": "pass", "returncode": 0, "output": "1 passed"}

    review_calls = []

    class ReviewModel:
        calls = 2
        reserved = 0.0
        cap = 1.0

        def query(self, messages, tools, seconds, *, model_override=None, thinking=False):
            review_calls.append((tools, thinking, messages))
            verdict = "NEEDS_FIX" if len(review_calls) == 1 else "PASS"
            return {"role": "assistant", "content": json.dumps({"verdict": verdict, "reason": "Check sibling helper."})}

    agent = Agent(
        {"instance_id": "pkg__pkg-1", "repo": "pkg", "problem_statement": "compute should fix x", "base_commit": "0" * 40, "tree": "0" * 40},
        files,
        {"seconds": 120, "max_checks": 12, "max_steps": 40},
        "full",
        ReviewModel(),
        tmp_path,
        lambda *a, **k: None,
        runner=runner,
        variant="v2-diff",
        enable="manual,behavior,p21,a_lite,algo",
    )

    # Unlimited inspect without assert & zero check quota used
    obs1 = agent.dispatch("inspect", {"code": "print(42)"})
    obs2 = agent.dispatch("inspect", {"code": "print(43)"})
    assert obs1["classification"] == "OBSERVATION_ONLY" and obs2["output"] == "observed_val=42"
    assert agent.checks.runs == 0 and not agent.checks.specs

    # Edit triggers nearby test suggestion + excerpt, and bad edit gets caught by auto repo regression
    edit_bad = agent.dispatch("edit", {"path": "pkg/core.py", "old": "def compute(x):\n    return x", "new": "def compute(x):\n    return x + 10"})
    assert "tests/test_core.py::test_compute_basic" in edit_bad["related_public_tests"]
    assert "assert compute(2) == 2" in edit_bad["first_test_excerpt"]["example"]

    targets = select_regression_targets(agent.ws.files, agent.ws.base, agent.ws.diff(), agent._initial_index, "compute")
    assert any("test_core.py" in t for t in targets)

    blocked_reg = agent.dispatch("submit", {})
    assert blocked_reg["review"] == "REGRESSION" and blocked_reg["auto_regressions"]

    # Fix patch -> passes auto regression -> hits standalone tool-free thinking review once -> blocks once
    agent.dispatch("edit", {"path": "pkg/core.py", "old": "def compute(x):\n    return x + 10", "new": "def compute(x):\n    return x + 1"})
    blocked_rev = agent.dispatch("submit", {})
    assert blocked_rev["reasoning_review"] == "Check sibling helper."
    assert len(review_calls) == 1 and review_calls[0][0] is None and review_calls[0][1] is True

    # Re-submit succeeds immediately without re-looping
    assert agent.dispatch("submit", {}) == "Submitted"
    assert parse_review_json('```json\n{"verdict": "PASS", "reason": "ok"}\n```')[0] == "PASS"
    assert isinstance(PersistentRunner()._docker(), list)


def test_persistent_runner_no_git_clean_x_and_django_support(monkeypatch):
    captured = []
    runner = PersistentRunner()
    runner.container_id = "cid"
    runner.task_key = ("django__django-11133", "0" * 40, "0" * 40)

    def fake_exec(script, seconds):
        captured.append(script)
        return "A7_CHECK_BEGIN\nRan 1 test in 0.01s\n\nOK\n", 0, False

    monkeypatch.setattr(runner, "_exec_capture", fake_exec)
    res = runner(
        {"instance_id": "django__django-11133", "repo": "django/django", "base_commit": "0" * 40, "tree": "0" * 40},
        "",
        "pytest",
        "tests/template_tests/test_response.py::SimpleTemplateResponseTest::test_set_content -q",
        30,
    )
    assert res["status"] == "pass"
    assert "git clean -fdx" not in captured[0]
    assert "git clean -fd -q 2>/dev/null || true" in captured[0]
    assert "tests/runtests.py --parallel 1 template_tests.test_response.SimpleTemplateResponseTest.test_set_content" in captured[0]


def test_algo_tool_tolerances_conftest_exclusion_and_inspect_nudge(tmp_path):
    files = {
        "pkg/core.py": "def compute(x):\n    return x\n",
        "tests/conftest.py": "def fixture_helper():\n    return 'compute'\n",
        "tests/sub/test_core.py": "from pkg.core import compute\n\ndef test_compute():\n    assert compute(1) == 1\n",
    }
    diff = "--- a/pkg/core.py\n+++ b/pkg/core.py\n@@ -1,2 +1,2 @@\n def compute(x):\n-    return x\n+    return x + 1\n"
    events = []

    class InspectLoopModel:
        calls = 0

        def __init__(self):
            self.seen_msgs = []

        def query(self, messages, tools, seconds, **_kw):
            self.calls += 1
            self.seen_msgs.append(list(messages))
            if self.calls <= 5:
                return {"role": "assistant", "tool_calls": [
                    {"id": f"i{self.calls}", "function": {"name": "inspect", "arguments": json.dumps({"code": f"print({self.calls})"})}}
                ]}
            return {"role": "assistant", "content": "done"}

    model = InspectLoopModel()
    agent = Agent(
        {"instance_id": "pkg__pkg-2", "repo": "pkg", "problem_statement": "compute wrong", "base_commit": "0" * 40, "tree": "0" * 40},
        files,
        {"seconds": 120, "max_checks": 12, "max_steps": 20},
        "full",
        model,
        tmp_path,
        lambda cat, **kw: events.append((cat, kw)),
        runner=lambda *a, **k: {"status": "pass", "returncode": 0, "output": "ok"},
        variant="v2-diff",
        enable="manual,behavior,p21,a_lite,algo",
    )
    # 1. conftest.py never selected in regression targets
    targets = select_regression_targets(files, files, diff, agent._initial_index, "compute")
    assert all("conftest.py" not in t for t in targets)

    # 2. read defaults start/count, search tolerates path scope, assertion-less check routes to inspect
    assert "1: def compute" in agent.dispatch("read", {"path": "pkg/core.py"})
    hits = agent.dispatch("search", {"query": "compute", "scope": "tests/sub"})
    assert hits and all(h["path"].startswith("tests/sub/") for h in hits)
    obs = agent.dispatch("check", {"kind": "probe", "body": "print(123)"})
    assert obs["classification"] == "OBSERVATION_ONLY" and agent.checks.runs == 0

    # 3. Reset inspect count & verify loop-break prompt triggers once after 5 inspects with no edit
    agent._algo_inspects = 0
    agent.run()
    assert any(cat == "algo_progress_hint" and kw["trigger"] == "inspect_obs" for cat, kw in events)
    assert any("concrete hypothesis" in m["content"] for m in model.seen_msgs[-1] if m["role"] == "user")
    assert "-m pytest" in algo_command("pytest", "testing/code/test_source.py -q")
    assert "-m pytest" in algo_command("pytest", "tests/sub/test_core.py -q")
