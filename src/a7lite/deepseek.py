"""DeepSeek Chat Completions and the Responses gateway."""
import json
import os
import time
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
import httpx
from .responses import ResponsesWire


class StopRun(Exception):
    pass


def read_key(root):
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    path = Path(root) / "secrets/deepseek.txt"
    if not key and path.is_file():
        key = path.read_text(encoding="utf-8-sig").strip()
    if not key.startswith("sk-") or not key.isascii() or len(key.split()) != 1:
        raise StopRun("Put a single DeepSeek API key into secrets/deepseek.txt")
    return key


def fee(usage, rates):
    total, output = int(usage["prompt_tokens"]), int(usage["completion_tokens"])
    hit = int(usage.get("prompt_cache_hit_tokens", (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)))
    if not 0 <= hit <= total or output < 0:
        raise ValueError("Invalid token counts")
    return ((total-hit)*rates[0] + hit*rates[1] + output*rates[2])/1_000_000


def rate_period(now):
    # Conservative on weekday public holidays; store both rate estimates.
    return "peak" if now.weekday() < 5 and (9 <= now.hour < 12 or 14 <= now.hour < 18) else "off_peak"


class Flash:
    def __init__(self, key, cfg, cap, event, transport=None):
        self.wire_api = cfg.get("wire_api") or ("responses" if cfg.get("api_base") else "direct")
        self.wire = ResponsesWire() if self.wire_api == "responses" else None
        if self.wire_api == "direct" and cfg["model"] != "deepseek-flash":
            raise ValueError("This profile is for deepseek-flash")
        self.cfg, self.cap, self.event = cfg, cap, event
        self.request_limit = cfg.get("max_steps")
        self.calls = self.tokens = 0
        self.cost = self.reserved = 0.0
        headers = {"Authorization": "Bearer " + key}
        if cfg.get("api_profile") == "opencode":
            # OpenCode Go requires a stable per-conversation session id and a
            # non-generic user agent; see https://opencode.ai/docs/console/go/.
            headers["x-opencode-session"] = os.getenv("OPENCODE_SESSION_ID", "").strip() or uuid.uuid4().hex
            headers["User-Agent"] = "a7-lite/1.0"
        self.client = httpx.Client(base_url=cfg.get("api_base", "https://api.deepseek.com"), trust_env=False, transport=transport,
                                   headers=headers)

    def close(self):
        self.client.close()

    def _request(self, raw, maximum, seconds):
        retries = self.cfg.get("retry_transient", False)
        deadline = time.monotonic() + seconds
        provider = (
            "SophNet" if self.cfg.get("api_profile") == "sophnet"
            else "OpenCode" if self.cfg.get("api_profile") == "opencode"
            else ("Sub2API" if self.wire else "DeepSeek")
        )
        connection_errors = (httpx.ConnectTimeout, httpx.ConnectError, httpx.PoolTimeout)
        for attempt in range(3 if retries else 1):
            remaining = deadline - time.monotonic()
            if remaining < 3:
                raise StopRun("TimeLimit")
            if retries and self.request_limit is not None and self.calls >= self.request_limit:
                raise StopRun("StepLimit")
            if self.reserved + maximum > self.cap:
                raise StopRun("CostLimit")
            self.calls += 1
            self.reserved += maximum
            period = rate_period(datetime.now(timezone(timedelta(hours=8))))
            delay = 0.75 * 2**attempt
            try:
                response = self.client.post(
                    "responses" if self.wire else "chat/completions", content=raw,
                    headers={"Content-Type": "application/json"}, timeout=min(110 if retries else 75, remaining),
                )
            except httpx.HTTPError as exc:
                reason = "ProviderNetworkError " + type(exc).__name__
                retryable = isinstance(exc, (*connection_errors, httpx.ReadTimeout, httpx.RemoteProtocolError))
                possible_charge = not isinstance(exc, connection_errors)
            else:
                if response.status_code == 200:
                    return response, period
                reason = f"{provider} HTTP {response.status_code}"
                retryable = response.status_code in (429, 502, 503, 504)
                possible_charge = response.status_code != 429
                retry_after = response.headers.get("Retry-After", "")
                if len(retry_after) <= 9 and retry_after.isascii() and retry_after.isdecimal():
                    delay = max(delay, int(retry_after))
            if not retries:
                raise StopRun(reason)
            if not possible_charge:
                self.reserved -= maximum
            again = (retryable and attempt < 2 and (self.request_limit is None or self.calls < self.request_limit)
                     and self.reserved + maximum <= self.cap and time.monotonic() + delay + 3 < deadline)
            self.event("api_attempt_failed", call=self.calls, reason=reason, retry=again,
                       possible_charge=possible_charge, reserved_cny=maximum if possible_charge else 0)
            if not again:
                raise StopRun(reason)
            time.sleep(delay)

    def query(self, messages, tools, seconds, *, model_override=None, thinking=False,
              enforce_thinking=False, max_tokens_override=None):
        if seconds < 3:
            raise StopRun("TimeLimit")
        data = dict(
            model=model_override or self.cfg["model"],
            messages=messages,
            max_tokens=max_tokens_override or self.cfg["max_output"],
            stream=False,
        )
        if tools:
            data["tools"] = tools
            data["tool_choice"] = "auto"
        elif self.wire:
            data["tools"] = []
            data["tool_choice"] = "auto"
        if "temperature" in self.cfg and self.cfg["temperature"] is not None:
            data["temperature"] = self.cfg["temperature"]
        if self.wire_api == "direct" or (enforce_thinking and self.cfg.get("api_profile") == "sophnet"):
            data["thinking"] = {"type": "enabled" if thinking else "disabled"}
        raw = json.dumps(self.wire.encode(data) if self.wire else data, ensure_ascii=False, separators=(",", ":")).encode()
        # Reserve before the call. Bytes + protocol margin overestimate input tokens.
        maximum = fee({"prompt_tokens": len(raw)+4096, "completion_tokens": data["max_tokens"]}, self.cfg["peak"])
        response, period = self._request(raw, maximum, seconds)
        billed = False
        try:
            payload = response.json()
            if self.wire:
                payload = self.wire.decode(payload)
            usage = payload["usage"]
            cost = fee(usage, self.cfg[period])
            peak = fee(usage, self.cfg["peak"])
            self.cost += cost
            self.reserved += peak - maximum
            self.tokens += usage["prompt_tokens"] + usage["completion_tokens"]
            self.event("usage", call=self.calls, model=payload.get("model"), period=period, usage=usage,
                       estimated_cny=cost, peak_cny=peak)
            billed = True
            choice = payload["choices"][0]
            msg = choice["message"]
            if choice["finish_reason"] == "length":
                return {"role": "assistant", "content": "Response truncated. Use a shorter edit."}
            return {"role": "assistant", "content": msg.get("content") or "",
                    **({"tool_calls": msg["tool_calls"]} if msg.get("tool_calls") else {})}
        except (IndexError, KeyError, TypeError, ValueError):
            if self.cfg.get("retry_transient") and not billed:
                self.event("api_attempt_failed", call=self.calls, reason="ProviderResponseError", retry=False,
                           possible_charge=True, reserved_cny=maximum)
            raise StopRun("ProviderResponseError") from None
