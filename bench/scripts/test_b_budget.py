from concurrent.futures import ThreadPoolExecutor

import pytest
from b_budget import DEFAULT_LIMIT, MAX_FINAL_LIMIT, MAX_RUN, Ledger, LimitReached, body_for, price


def test_charge_and_reservation_survive_restart(tmp_path):
    ledger = Ledger(tmp_path)
    first = ledger.reserve("mini", 1000000, "first", MAX_RUN)
    ledger.reserve("enhanced", 2000000, "lost", MAX_RUN)
    assert (
        ledger.finish(
            first, {"prompt_tokens": 100, "completion_tokens": 10, "prompt_tokens_details": {"cached_tokens": 70}}
        )
        == 72750
    )
    restarted = Ledger(tmp_path)
    stats = restarted.summary()
    assert stats["charged_usd"] == 0.00007275
    assert stats["held_usd"] == 0.002 and stats["requests"] == {"charged": 1, "reserved": 1}
    assert restarted.summary("mini")["held_usd"] == 0
    with pytest.raises(ValueError, match="settled"):
        restarted.finish(first, None)


def test_concurrency_and_both_limits(tmp_path):
    ledger = Ledger(tmp_path, limit=110)

    def try_call(i):
        try:
            return ledger.reserve(str(i), 30, "request", 80)
        except LimitReached:
            return None

    with ThreadPoolExecutor(6) as pool:
        tickets = [t for t in pool.map(try_call, range(9)) if t]
    assert len(tickets) == 3
    assert ledger.summary()["held_usd"] == 0.00000009
    ledger.finish(tickets[0], None)
    ledger.reserve("own", 22, "first", 40)
    with pytest.raises(LimitReached):
        ledger.reserve("own", 19, "next", 40)
    with pytest.raises(ValueError):
        Ledger(tmp_path, limit=DEFAULT_LIMIT + 1)
    with pytest.raises(ValueError):
        Ledger(tmp_path, limit=120)


def test_reject_non_text_inputs_and_unpriced_tools():
    with pytest.raises(ValueError):
        body_for([{"role": "user", "content": [{"type": "image"}]}], [])
    with pytest.raises(ValueError):
        body_for([], [{"type": "web_search"}])
    payload = body_for([{"role": "user", "content": "public", "extra": {"hidden": "never send"}}], [])
    assert payload["messages"] == [{"role": "user", "content": "public"}]
    assert not payload["store"] and payload["n"] == 1
    assert "tool_choice" not in payload
    action = body_for([{"role": "user", "content": "public"}], [{"type": "function"}])
    assert action["tool_choice"] == "required" and action["parallel_tool_calls"] is False
    assert price(1_000_000, 0, 1_000_000) == 5_250_000_000
    with pytest.raises(ValueError):
        price(1, 2, 3)


def test_swe_cache_content_blocks_are_text_only():
    block = {"type": "text", "text": "issue", "cache_control": {"type": "ephemeral"}}
    messages = [{"role": "user", "content": [block, {"type": "text", "text": " detail"}]}]
    assert body_for(messages, [])["messages"] == [{"role": "user", "content": "issue detail"}]
    assert messages[0]["content"][0] == block
    for other in ({"type": "image"}, block | {"url": "extra"}, block | {"text": 3}):
        with pytest.raises(ValueError, match="Only text"):
            body_for([{"role": "user", "content": [block, other]}], [])


def test_action_and_review_share_one_call_limit(tmp_path):
    db = Ledger(tmp_path)
    ticket = db.reserve("one", 100000, "first", MAX_RUN, call_limit=2)
    db.finish(ticket, {"prompt_tokens": 3, "completion_tokens": 4})
    db.reserve("one", 100000, "second", MAX_RUN, call_limit=2)
    with pytest.raises(LimitReached, match="calls"):
        db.reserve("one", 100000, "review", MAX_RUN, call_limit=2)
    db.reserve("two", 100000, "independent", MAX_RUN, call_limit=2)


def test_final_allowance_is_global_explicit_and_limited_to_the_authorized_tasks(tmp_path):
    ledger = Ledger(tmp_path)
    keys = [f"org__repo-{n}" for n in range(20)]
    for index in range(27):
        ledger.reserve(str(index), 500_000_000, "uncertain", MAX_RUN)
    assert ledger.summary()["held_usd"] == 13.5
    with pytest.raises(LimitReached):
        ledger.reserve("h01/org__repo-1/ABC-Guide", 1, "no approval", MAX_RUN)
    with pytest.raises(ValueError, match="distinct"):
        ledger.authorize_final([keys[0]] * 20, ceiling=MAX_FINAL_LIMIT)
    with pytest.raises(ValueError, match="ceiling"):
        ledger.authorize_final(keys, ceiling=MAX_FINAL_LIMIT + 1)
    ledger.authorize_final(keys, ceiling=MAX_FINAL_LIMIT)
    ledger = Ledger(tmp_path)
    with pytest.raises(ValueError, match="already"):
        ledger.authorize_final(keys, ceiling=MAX_FINAL_LIMIT)
    for ident in ["dev/org__repo-1/ABC-Guide", "h01/org__repo-20/ABC-Guide", "h01/org__repo-1/mini"]:
        with pytest.raises(LimitReached):
            ledger.reserve(ident, 1, "outside", MAX_RUN)
    for n in range(4):
        ledger.reserve(f"h01/org__repo-{n}/ABC-Guide", 250_000_000, "final", 300_000_000)
    with pytest.raises(LimitReached):
        ledger.reserve("h01i/org__repo-1/ABC-Guide-Preview", 1, "same ceiling", MAX_RUN)
    assert ledger.summary()["held_usd"] == 14.5
