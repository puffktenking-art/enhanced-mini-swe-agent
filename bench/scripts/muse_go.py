"""Subscription-only transport for both agents, with per-call receipts. No alternate endpoint."""

from pathlib import Path
from datetime import datetime, timezone
import hashlib, json, time, uuid
import httpx
from b_budget import LimitReached, ProviderError, body_for
from b_mini import MeteredMini

BASE = "https://opencode.ai/inference/go"
URL = BASE + "/openai/v1/responses"
MODEL = "muse-spark-1.3-contributor"
RATES = (0.10, 0.002, 0.20)
import os

LAB = Path.cwd()


def session() -> httpx.Client:
    token = os.environ.get("OPENCODE_API_KEY", "").strip()
    if not token:
        raise ProviderError("Set OPENCODE_API_KEY for live trials")
    return httpx.Client(
        headers={
            "Authorization": "Bearer " + token,
            "User-Agent": "B-Trace/1.0",
            "x-opencode-session": str(uuid.uuid4()),
        },
        timeout=60,
        follow_redirects=False,
    )


SHARED = LAB / "quota.stop"


def stop_batch(reason, usage=None):
    if (
        "subscription limit" in reason
        or "429" in reason
        or "402" in reason
        or "Coverage" in reason
    ):
        SHARED.touch()
    # Exclusive first-writer marker. Other workers consult it before any new completion.
    try:
        with (LAB / "pause").open("x", encoding="utf8") as file:
            json.dump(
                dict(
                    reason=reason,
                    utc=datetime.now(timezone.utc).isoformat(),
                    usage=usage,
                ),
                file,
            )
    except FileExistsError:
        pass


GATEWAY_ERRORS = {502, 503, 504}


def allowance():
    if SHARED.exists() or (LAB / "pause").exists():
        raise ProviderError("Run paused")
    try:
        with session() as conn:
            for attempt in range(8):
                try:
                    r = conn.get(BASE + "/v1/usage", timeout=20)
                    if r.status_code in GATEWAY_ERRORS and attempt < 4:
                        time.sleep(3 * 2**attempt)
                        continue
                    break
                except httpx.HTTPError:
                    if attempt == 7:
                        raise
                    time.sleep(4 * (attempt + 1))
            if r.status_code != 200:
                stop_batch("Allowance HTTP " + str(r.status_code))
                raise ProviderError(f"Go allowance HTTP {r.status_code}")
            d = r.json()["usage"]
            vals = {k: d[k]["percent"] for k in ("rolling", "weekly", "monthly")}
            if any(d[k]["status"] != "ok" or not 0 <= v < 100 for k, v in vals.items()):
                stop_batch("Go subscription limit", vals)
                raise ProviderError("Go allowance paused")
            return vals
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        stop_batch("Go allowance unavailable")
        raise ProviderError("Go allowance unavailable") from None


def fee(i, c, o):
    if not (0 <= c <= i and o >= 0):
        raise ValueError("Invalid metering")
    return ((i - c) * 100 + c * 2 + o * 200) / 1e9


def append(p, d):
    with p.open("a", encoding="utf8", newline="\n") as stream:
        stream.write(json.dumps(d) + "\n")


class Client:
    def __init__(self, conn, path):
        self.conn, self.path = conn, path
        self.memory = {}
        self.attempts = 0
        self.peak = self.last_cost = 0.0
        self.deadline = time.monotonic() + 600

    def complete(self, messages, tools):
        body = body_for(messages, tools)
        history = []
        for msg in body["messages"]:
            if msg.get("tool_calls"):
                history.extend(self.memory[msg["tool_calls"][0]["id"]])
            elif msg["role"] == "tool":
                history.append(
                    dict(
                        type="function_call_output",
                        call_id=msg["tool_call_id"],
                        output=msg["content"],
                    )
                )
            else:
                history.append(dict(role=msg["role"], content=msg.get("content", "")))
        payload = dict(
            model=MODEL,
            input=history,
            tools=[dict(type="function", **item["function"]) for item in body["tools"]],
            tool_choice="auto",
            parallel_tool_calls=False,
            reasoning=dict(effort="medium"),
            store=False,
            stream=False,
            temperature=0,
            max_output_tokens=8192,
        )
        assert {x["function"]["name"] for x in tools} in (
            {"bash"},
            {"bash", "str_replace_editor", "submit"},
        )
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        if self.conn.headers["authorization"].split()[-1].encode() in data:
            raise ProviderError("Suppressed unsafe prompt")
        reserve = fee(len(data) + 4096 + 128 * len(messages), 0, 8192)
        if (
            self.peak + reserve > 0.30
            or self.attempts >= 250
            or self.deadline - time.monotonic() < 3
        ):
            raise LimitReached("Local limit")
        if SHARED.exists() or (LAB / "pause").exists():
            raise ProviderError("Manual pause")
        start = time.monotonic()
        factor = 1
        signature = hashlib.sha256(data).hexdigest()
        for attempt in range(5):
            if SHARED.exists() or (LAB / "pause").exists():
                raise ProviderError("Manual pause")
            if (self.attempts >= 250 or self.peak + reserve > 0.30
                    or self.deadline - time.monotonic() < 3):
                raise LimitReached("Local limit")
            self.attempts += 1
            meta = dict(index=self.attempts, utc=datetime.now(timezone.utc).isoformat(),
                        reserve=reserve, signature=signature, attempt=attempt + 1)
            append(self.path / "requests.jsonl", meta)
            try:
                r = self.conn.post(
                    URL,
                    content=data,
                    headers={"content-type": "application/json"},
                    timeout=min(180, max(1, self.deadline - time.monotonic())),
                )
                if r.status_code in GATEWAY_ERRORS:
                    # An upstream request could have been metered without a receipt.
                    self.peak += reserve
                    delay = 5 * 2**attempt
                    retry = attempt < 4 and self.deadline - time.monotonic() >= delay + 3
                    append(self.path / "gateway.jsonl", meta | dict(
                        status=r.status_code, delay=delay if retry else 0))
                    if attempt == 4:
                        break
                    if not retry:
                        raise LimitReached("TimeExceeded")
                    time.sleep(delay)
                    continue
                break
            except httpx.ReadTimeout as exc:
                if self.deadline - time.monotonic() <= 1:
                    append(
                        self.path / "deadline.jsonl",
                        meta
                        | dict(reason="ReadTimeout", elapsed=time.monotonic() - start),
                    )
                    raise LimitReached("TimeExceeded") from None
                stop_batch("Go ReadTimeout")
                raise ProviderError("Go ReadTimeout") from None
            except (
                httpx.RemoteProtocolError,
                httpx.ConnectError,
                httpx.ReadError,
            ) as exc:
                self.peak += reserve
                if attempt == 4 or self.deadline - time.monotonic() < 25:
                    stop_batch("Go " + type(exc).__name__)
                    raise ProviderError("Go " + type(exc).__name__) from None
                append(
                    self.path / "transport.jsonl",
                    dict(
                        attempt=attempt, index=self.attempts, error=type(exc).__name__
                    ),
                )
                time.sleep(5 * (attempt + 1))
                allowance()
            except httpx.HTTPError as exc:
                stop_batch("Go " + type(exc).__name__)
                raise ProviderError("Go " + type(exc).__name__) from None
        if r.status_code != 200:
            stop_batch(f"Go HTTP {r.status_code}")
            raise ProviderError(f"Go HTTP {r.status_code}")
        response = r.json()
        u = response["usage"]
        if (
            response.get("model") != MODEL
            or u.get("cost") != 0
            or u.get("opencode", {}).get("billing_source") != "go"
        ):
            stop_batch("Coverage, model or reasoning mismatch")
            raise ProviderError("Coverage, model or reasoning mismatch")
        items = response["output"]
        calls = []
        texts = []
        for item in items:
            if item["type"] == "function_call":
                cid = item["call_id"]
                self.memory[cid] = items
                calls.append(
                    dict(
                        id=cid,
                        type="function",
                        function=dict(name=item["name"], arguments=item["arguments"]),
                    )
                )
            if item["type"] == "message":
                texts.extend(
                    x["text"] for x in item["content"] if x.get("type") == "output_text"
                )
        i, c, o = (
            u["input_tokens"],
            u["input_tokens_details"]["cached_tokens"],
            u["output_tokens"],
        )
        finish = (
            "length"
            if response["status"] == "incomplete"
            else "tool_calls" if calls else "stop"
        )
        msg = dict(role="assistant", content="".join(texts), tool_calls=calls)
        response = dict(
            id=response["id"],
            object="chat.completion",
            model=MODEL,
            choices=[dict(index=0, message=msg, finish_reason=finish)],
            usage=dict(
                prompt_tokens=i,
                completion_tokens=o,
                total_tokens=i + o,
                completion_tokens_details=u.get("output_tokens_details", {}),
            ),
        )
        assert i + o == u["total_tokens"] and i > 0
        base = fee(i, c, o)
        self.last_cost = factor * base
        self.peak += base
        append(
            self.path / "receipts.jsonl",
            meta
            | dict(
                model=MODEL,
                cost=u["cost"],
                input=i,
                cached=c,
                output=o,
                base=base,
                factor=factor,
                reference=self.last_cost,
                seconds=round(time.monotonic() - start, 3),
                finish=response["choices"][0]["finish_reason"],
            ),
        )
        if base > reserve or self.peak > 0.30:
            raise ProviderError("Unexpected cost accounting")
        return response


def model(client, config):
    m = MeteredMini(client, config)
    m.config.model_name = "openai/" + MODEL
    return m
