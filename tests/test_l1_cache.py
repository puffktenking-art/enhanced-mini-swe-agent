"""Offline unit tests for Algo+L1 task-scoped working-memory caches."""
import json
import httpx
import pytest

from a7lite.agent import Agent
from a7lite.algo import run_submit_review
from a7lite.deepseek import Flash
from a7lite.features import resolve
from a7lite.workspace import digest


def _task():
    return {
        "instance_id": "pkg__pkg-42",
        "repo": "pkg",
        "problem_statement": "compute returns wrong value in pkg/core.py",
        "base_commit": "0" * 40,
        "tree": "0" * 40,
    }


def _files():
    return {
        "pkg/core.py": "\n".join(
            [
                "def compute(x):",
                "    return x",
                "",
                "def extra_helper(y):",
                "    return y + 1",
                *[f"val_{i} = {i}" for i in range(1, 30)],
            ]
        ) + "\n",
        "pkg/other.py": "\n".join(f"other_{i} = '{'z' * 80}'" for i in range(1, 90)) + "\n",
        "tests/test_core.py": "from pkg.core import compute\n\ndef test_compute_ok():\n    assert compute(2) == 2\n",
    }


def test_l1_feature_switch_constraints():
    enabled = resolve("v2-diff", "full", "manual,behavior,p21,a_lite,algo,l1")
    assert {"algo", "l1"} <= enabled
    assert "lean" not in enabled
    with pytest.raises(ValueError, match="l1 requires algo"):
        resolve("v2-diff", "full", "manual,behavior,p21,a_lite,l1")


@pytest.mark.parametrize("control_passes", [True, False])
def test_adaptive_submit_requires_targeted_regression_evidence(tmp_path, control_passes):
    events, runner_calls = [], []

    def runner(task, patch, kind, body, seconds):
        runner_calls.append((bool(patch), body))
        assert (kind, body) == ("pytest", "tests/test_core.py::test_compute_ok")
        if not patch or control_passes:
            return {"status": "pass", "returncode": 0, "output": "1 passed"}
        return {"status": "fail", "returncode": 1,
                "output": "FAILED tests/test_core.py::test_compute_ok - AssertionError"}

    class NoExtraModel:
        calls = 0

        def query(self, *_args, **_kwargs):
            pytest.fail("Conclusive local evidence should skip the extra model review")

    agent = Agent(_task(), _files(), {"seconds": 120, "max_checks": 8, "max_steps": 10},
                  "full", NoExtraModel(), tmp_path, lambda category, **kw: events.append((category, kw)), runner=runner,
                  variant="v2-diff", enable="manual,behavior,p21,a_lite,algo,l1,adaptive_verify")
    agent.dispatch("edit", {"path": "pkg/core.py", "old": "    return x", "new": "    return x if x > 0 else 0"})
    agent.checks.evidence_store.record(digest(agent.ws.diff()), "issue", "probe", "issue scenario", {
        "classification": "FIXED", "valid": True, "signature": "", "summary": "Reproduced and fixed",
    })
    result = agent.dispatch("submit", {})
    assert runner_calls == [(False, "tests/test_core.py::test_compute_ok"),
                            (True, "tests/test_core.py::test_compute_ok")]
    assert agent.checks.runs == 2
    assert agent.done == control_passes
    if control_passes:
        assert result == "Submitted"
        assert any(kind == "submit_review_skipped" for kind, _ in events)
    else:
        assert result["review"] == "REGRESSION"
        assert not any(kind == "submit_review_skipped" for kind, _ in events)


def test_l1_read_cache_selective_invalidation_and_reread(tmp_path):
    events = []

    class StubModel:
        calls = 0

        def __init__(self):
            self.payloads = []

        def query(self, messages, tools, seconds, **_kw):
            self.calls += 1
            if self.calls == 1:
                return {"role": "assistant", "tool_calls": [
                    {"id": "r1", "function": {"name": "read", "arguments": json.dumps({"path": "pkg/other.py", "start": 1, "count": 85})}},
                ]}
            if self.calls == 2:
                self.payloads.append(messages[-1]["content"])
                # Overlapping slice on pkg/other.py should hit L1 line cache even though first read > 5200 chars
                return {"role": "assistant", "tool_calls": [
                    {"id": "r2", "function": {"name": "read", "arguments": json.dumps({"path": "pkg/other.py", "start": 10, "count": 78})}},
                ]}
            if self.calls == 3:
                self.payloads.append(messages[-1]["content"])
                return {"role": "assistant", "tool_calls": [
                    {"id": "r3", "function": {"name": "read", "arguments": json.dumps({"path": "pkg/other.py", "start": 10, "count": 10, "reread": True})}},
                ]}
            self.payloads.append(messages[-1]["content"])
            return {"role": "assistant", "content": "done"}

    model = StubModel()
    agent = Agent(
        _task(),
        _files(),
        {"seconds": 120, "max_checks": 8, "max_steps": 10},
        "full",
        model,
        tmp_path,
        lambda cat, **kw: events.append((cat, kw)),
        variant="v2-diff",
        enable="manual,behavior,p21,a_lite,algo,l1",
    )
    assert agent.l1 is not None
    assert "reread" in agent.schemas["read"]["properties"]
    agent.run()

    # First read (>6800 chars) is cached without middle clipping; overlapping read skips cached lines
    assert "50: other_50 =" in model.payloads[0]
    assert "unchanged lines already shown" in model.payloads[1]
    assert "86: other_86 =" in model.payloads[1]
    assert "10: other_10 =" in model.payloads[2]
    assert any(cat == "read_overlap" and kw["path"] == "pkg/other.py" for cat, kw in events)

    # Selective invalidation: editing pkg/core.py drops pkg/core.py line cache while keeping pkg/other.py
    agent.read_lines["pkg/core.py"] = {"1": "1: def compute(x):", "2": "2:     return x"}
    agent.dispatch("edit", {"path": "pkg/core.py", "old": "    return x", "new": "    return x + 1"})
    assert "pkg/core.py" not in agent.read_lines
    assert "pkg/other.py" in agent.read_lines

    # Index cache reuses base Navigation on restore("base")
    v1_index = agent.get_index()
    assert v1_index is not agent._initial_index
    agent.dispatch("restore", {"snapshot": "base"})
    assert agent.get_index() is agent._initial_index


def test_l1_search_inspect_path_hints_and_negative_budget_caches(tmp_path):
    events = []
    runner_calls = []

    def runner(task, patch, kind, body, seconds=45):
        runner_calls.append((bool(patch), kind, body))
        if kind == "inspect":
            return {"status": "pass", "returncode": 0, "output": "obs=1"}
        if kind == "pytest" and "broken_control" in body:
            return {"status": "fail", "returncode": 1, "output": "AssertionError"}
        if kind == "probe":
            # Passes on base if broken_control, or fails on base (valid issue probe) -> passes after edit
            ok = bool(patch) and ("return x + 1" in patch)
            return {"status": "pass" if ok else "fail", "returncode": 0 if ok else 1, "output": "ok" if ok else "err"}
        return {"status": "pass", "returncode": 0, "output": "1 passed"}

    class NoopModel:
        calls = 0

        def query(self, *_a, **_kw):
            return {"role": "assistant", "content": "done"}

    agent = Agent(
        _task(),
        _files(),
        {"seconds": 120, "max_checks": 5, "max_steps": 20},
        "full",
        NoopModel(),
        tmp_path,
        lambda cat, **kw: events.append((cat, kw)),
        runner=runner,
        variant="v2-diff",
        enable="manual,behavior,p21,a_lite,algo,l1",
    )

    # 1. Inspect cache: second identical inspect hits L1 without spawning runner
    obs1 = agent.dispatch("inspect", {"code": "print(123)"})
    obs2 = agent.dispatch("inspect", {"code": "  print(123)\n"})
    assert obs1["output"] == "obs=1" and not obs1.get("cached")
    assert obs2["output"] == "obs=1" and obs2.get("cached") is True
    assert len([c for c in runner_calls if c[1] == "inspect"]) == 1

    # 2. Fuzzy path hint for misspelled read & edit paths
    with pytest.raises(ValueError, match="Did you mean: pkg/core.py"):
        agent.dispatch("read", {"path": "core.py", "start": 1, "count": 10})
    with pytest.raises(ValueError, match="Did you mean: pkg/core.py"):
        agent.dispatch("edit", {"path": "core.py", "old": "x", "new": "y"})

    # Base control check before any edit (1 run) -> can be reused after edit in 1 slot
    base_ctrl = agent.dispatch("check", {"kind": "pytest", "body": "tests/test_core.py", "role": "control"})
    assert base_ctrl["classification"] == "BASE_CONTROL"

    # 3. Search cache: first returns list, normalized repeat after unrelated edit hits L1 cache
    s1 = agent.dispatch("search", {"query": "extra_helper", "mode": "grep", "scope": "source"})
    assert isinstance(s1, list) and any(h["path"] == "pkg/core.py" for h in s1)
    agent.dispatch("edit", {"path": "pkg/other.py", "old": "other_1 = '", "new": "other_1 = 'edited_"})
    s2 = agent.dispatch("search", {"query": "  extra_helper  ", "mode": "grep", "scope": "source"})
    assert isinstance(s2, dict) and s2["l1_cache_hit"] is True
    assert "pkg/core.py" in s2["paths"]

    # Editing pkg/core.py to remove/add match invalidates stale search reuse safely
    agent.dispatch("edit", {"path": "pkg/core.py", "old": "return x", "new": "return x + 1"})
    s3 = agent.dispatch("search", {"query": "return x + 1", "mode": "grep", "scope": "source"})
    assert isinstance(s3, list) and any(h["path"] == "pkg/core.py" for h in s3)

    # 4. Rejected base-check negative cache: second attempt skips runner and returns cached_rejection + suggestions
    rej1 = agent.dispatch("check", {"kind": "pytest", "body": "tests/test_core.py -k broken_control", "role": "control"})
    assert rej1["qualified"] is False
    calls_before = len(runner_calls)
    rej2 = agent.dispatch("check", {"kind": "pytest", "body": "tests/test_core.py  -k  broken_control ", "role": "control"})
    assert rej2["cached_rejection"] is True
    assert "control_suggestions" in rej2
    assert len(runner_calls) == calls_before

    # 5. Budget lock guidance: consume 2 more runs (1+1+2 = 4 of max_checks=5 -> 1 remaining)
    probe_ok = agent.dispatch("check", {"kind": "probe", "body": "from pkg.core import compute\nassert compute(2) == 3", "role": "issue"})
    assert probe_ok["classification"] == "FIXED"
    assert agent.checks.limit - agent.checks.runs == 1

    # New uncached probe needs 2 slots -> L1 guidance explains only base-cached check costs 1 slot (1st hit),
    # then warns to stop calling check & submit (2nd hit)
    with pytest.raises(ValueError, match="Only checks already run on base cost 1 slot"):
        agent.dispatch("check", {"kind": "probe", "body": "from pkg.core import compute\nassert compute(4) == 5", "role": "issue"})
    with pytest.raises(ValueError, match="Stop calling check; review your active patch with diff and call submit now."):
        agent.dispatch("check", {"kind": "probe", "body": "from pkg.core import compute\nassert compute(5) == 6", "role": "issue"})


def test_sophnet_adaptive_thinking_and_review_max_tokens():
    sent = []

    def respond(req):
        body = json.loads(req.content)
        sent.append(body)
        return httpx.Response(200, json={
            "model": body["model"],
            "usage": {"prompt_tokens": 20, "completion_tokens": 5},
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": '{"verdict":"PASS","reason":"ok"}'}}],
        })

    cfg = {
        "model": "DeepSeek-V4.1-Flash-1214",
        "api_profile": "sophnet",
        "api_base": "https://www.sophnet.com/api/open-apis/v1",
        "wire_api": "chat",
        "temperature": 0.0,
        "max_output": 8192,
        "peak": [1.0, 0.2, 4.0],
        "off_peak": [1.0, 0.2, 4.0],
    }
    model = Flash("sn-test-key", cfg, 1.0, lambda *a, **k: None, transport=httpx.MockTransport(respond))
    try:
        # Standard Algo (enforce_thinking=False): unchanged behavior
        model.query([{"role": "user", "content": "hi"}], None, 30)
        assert "thinking" not in sent[0] and sent[0]["max_tokens"] == 8192

        # L1 adaptive mode toggles thinking dynamically on SophNet
        model.query([{"role": "user", "content": "read"}], None, 30, thinking=False, enforce_thinking=True)
        assert sent[1]["thinking"] == {"type": "disabled"} and sent[1]["max_tokens"] == 8192

        model.query([{"role": "user", "content": "edit"}], None, 30, thinking=True, enforce_thinking=True)
        assert sent[2]["thinking"] == {"type": "enabled"}

        # Pre-submit review caps max_tokens to 2048
        v, _ = run_submit_review(model, cfg, "issue", "diff", {}, {}, 30)
        assert v == "PASS"
        assert sent[3]["thinking"] == {"type": "enabled"} and sent[3]["max_tokens"] == 2048
    finally:
        model.close()


def test_l1_adaptive_loop_read_related_footer_and_diff_shortcut(tmp_path):
    files = {
        "pkg/core.py": (
            "def leaf(v):\n"
            "    return v\n\n"
            "def compute(x):\n"
            "    return leaf(x)\n"
        ),
        "pkg/caller.py": "from pkg.core import compute\n\ndef entry(z):\n    return compute(z)\n",
        "tests/test_core.py": "from pkg.core import compute\n\ndef test_compute_ok():\n    assert compute(2) == 3\n",
    }
    events = []

    class AdaptiveStubModel:
        def __init__(self):
            self.calls = 0
            self.thinking_history = []
            self.payloads = []

        def query(self, messages, tools, seconds, *, thinking=False, enforce_thinking=False, **_kw):
            idx = self.calls
            self.calls += 1
            self.thinking_history.append((idx, thinking, enforce_thinking))
            self.payloads.append(messages[-1]["content"])
            if idx == 0:
                return {"role": "assistant", "tool_calls": [
                    {"id": "t1", "function": {"name": "read", "arguments": json.dumps({"path": "pkg/core.py", "start": 4, "count": 2})}},
                ]}
            if idx == 1:
                return {"role": "assistant", "tool_calls": [
                    {"id": "t2", "function": {"name": "read", "arguments": json.dumps({"path": "pkg/core.py", "start": 4, "count": 2, "reread": True})}},
                ]}
            if idx == 2:
                return {"role": "assistant", "tool_calls": [
                    {"id": "t3", "function": {"name": "edit", "arguments": json.dumps({"path": "pkg/core.py", "old": "return leaf(x)", "new": "return leaf(x) + 1"})}},
                ]}
            if idx == 3:
                return {"role": "assistant", "tool_calls": [
                    {"id": "t4", "function": {"name": "check", "arguments": json.dumps({"kind": "probe", "body": "from pkg.core import compute\nassert compute(2) == 3", "role": "issue"})}},
                ]}
            return {"role": "assistant", "tool_calls": [{"id": "t5", "function": {"name": "submit", "arguments": "{}"}}]}

    def runner(task, patch, kind, body, seconds=45):
        if kind == "probe":
            ok = bool(patch) and ("+ 1" in patch)
            return {"status": "pass" if ok else "fail", "returncode": 0 if ok else 1, "output": "ok"}
        return {"status": "pass", "returncode": 0, "output": "1 passed"}

    model = AdaptiveStubModel()
    agent = Agent(
        _task(),
        files,
        {"seconds": 120, "max_checks": 8, "max_steps": 15},
        "full",
        model,
        tmp_path,
        lambda cat, **kw: events.append((cat, kw)),
        runner=runner,
        variant="v2-diff",
        enable="manual,behavior,p21,a_lite,algo,l1",
    )
    patch, summary = agent.run()
    assert summary["exit"] == "Submitted" and "+ 1" in patch

    # Adaptive thinking schedule: initial reads=False, synthesis turn 3=True, verify edit=False, verified submit=False, submit_review=True
    assert model.thinking_history == [
        (0, False, True),
        (1, False, True),
        (2, True, True),
        (3, False, True),
        (4, False, True),
        (5, True, True),
    ]

    # Related footer appears once on compute read with callees/callers/tests, and is not repeated on reread
    assert "[L1 Related for compute:" in model.payloads[1]
    assert "pkg/core.py:1" in model.payloads[1] and "pkg/caller.py:3" in model.payloads[1]
    assert "tests/test_core.py::test_compute_ok" in model.payloads[1]
    assert "[L1 Related for compute:" not in model.payloads[2]

    # Edit returns diff_included=True cleanly without needing an extra diff call
    assert '"diff_included": true' in model.payloads[3]
