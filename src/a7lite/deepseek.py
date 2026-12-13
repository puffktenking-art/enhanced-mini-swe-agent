"""DeepSeek Chat Completions, Flash non-thinking. No automatic paid retries."""
import json
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path
import httpx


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
        if cfg["model"] != "deepseek-flash":
            raise ValueError("This profile is for deepseek-flash")
        self.cfg, self.cap, self.event = cfg, cap, event
        self.calls = self.tokens = 0
        self.cost = self.reserved = 0.0
        self.client = httpx.Client(base_url="https://api.deepseek.com", trust_env=False, transport=transport,
                                   headers={"Authorization": "Bearer " + key})

    def close(self):
        self.client.close()

    def query(self, messages, tools, seconds):
        if seconds < 3:
            raise StopRun("TimeLimit")
        data = dict(model=self.cfg["model"], messages=messages, tools=tools, tool_choice="auto",
                    thinking={"type": "disabled"}, max_tokens=self.cfg["max_output"], stream=False)
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        period = rate_period(datetime.now(timezone(timedelta(hours=8))))
        # Reserve before the call. Bytes + protocol margin overestimate input tokens.
        maximum = fee({"prompt_tokens": len(raw)+4096, "completion_tokens": data["max_tokens"]}, self.cfg["peak"])
        if self.reserved + maximum > self.cap:
            raise StopRun("CostLimit")
        self.calls += 1
        self.reserved += maximum
        try:
            response = self.client.post("/chat/completions", content=raw, headers={"Content-Type": "application/json"},
                                        timeout=min(75, seconds))
        except httpx.HTTPError as exc:
            raise StopRun("ProviderNetworkError " + type(exc).__name__) from None
        if response.status_code != 200:
            raise StopRun(f"DeepSeek HTTP {response.status_code}")
        try:
            payload = response.json()
            usage = payload["usage"]
            cost = fee(usage, self.cfg[period])
            peak = fee(usage, self.cfg["peak"])
            self.cost += cost
            self.reserved += peak - maximum
            self.tokens += usage["prompt_tokens"] + usage["completion_tokens"]
            self.event("usage", call=self.calls, model=payload.get("model"), period=period, usage=usage,
                       estimated_cny=cost, peak_cny=peak)
            choice = payload["choices"][0]
            msg = choice["message"]
            if choice["finish_reason"] == "length":
                return {"role": "assistant", "content": "Response truncated. Use a shorter edit."}
            return {"role": "assistant", "content": msg.get("content") or "",
                    **({"tool_calls": msg["tool_calls"]} if msg.get("tool_calls") else {})}
        except (IndexError, KeyError, TypeError, ValueError):
            raise StopRun("ProviderResponseError") from None
