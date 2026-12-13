"""Reservations include unanswered requests, across all development workers."""

import json
import os
import time
from pathlib import Path

import httpx
from openai import OpenAI
from openai.types.chat import ChatCompletion

from experiments.v7.ledger import Ledger
from minisweagent.exceptions import LimitsExceeded
from minisweagent.models.litellm_model import LitellmModel
from minisweagent.models.utils.actions_toolcall import BASH_TOOL

MODEL = "gpt-5.4-mini"
# Quarter-microdollars. Charge even cached input at the full rate.
UNITS_PER_USD = 4_000_000
MAX_UNITS = 1_900_000  # $0.475 per pilot case after the failed transport reservations.
OUTPUT_LIMIT = 2048


class BudgetModel(LitellmModel):
    abort_exceptions = [Exception]  # Disable the inherited retry loop.

    def __init__(self, root: Path, out: Path, deadline: float, config: dict):
        super().__init__(**(config | {"model_name": f"openai/{MODEL}", "model_kwargs": {}}))
        self.root = root
        self.case = out.name
        self.budget = Ledger(root)
        self.call_limit = 30
        self.ledger = out / "usage.jsonl"
        self.ledger.touch(exist_ok=False)
        self.deadline = deadline
        self.phase = "draft"
        self.calls = self._units = 0
        self._last_cost = 0.0

    @property
    def spent(self) -> float:
        return self._units / UNITS_PER_USD

    def _calculate_cost(self, response: ChatCompletion) -> dict:
        return {"cost": self._last_cost}

    def _query(self, messages: list[dict], **kwargs) -> ChatCompletion:
        # Strip SDK response-only fields when sending the conversation back.
        request = {
            "model": MODEL,
            "messages": [
                {k: m[k] for k in ("role", "content", "tool_calls", "tool_call_id") if m.get(k) is not None}
                for m in messages
            ],
            "tools": [BASH_TOOL],
            "max_completion_tokens": OUTPUT_LIMIT,
            "store": False,
        }
        return self._complete(request)

    def propose(self, prompt: str) -> dict:
        response = self._complete(
            {
                "model": MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "source_repair",
                        "strict": True,
                        "schema": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["diagnosis", "edits"],
                            "properties": {
                                "diagnosis": {"type": "string"},
                                "edits": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "additionalProperties": False,
                                        "required": ["path", "old", "new"],
                                        "properties": {k: {"type": "string"} for k in ("path", "old", "new")},
                                    },
                                },
                            },
                        },
                    },
                },
                "reasoning_effort": "low",
                "max_completion_tokens": 4096,
                "store": False,
            }
        )
        if response.choices[0].finish_reason != "stop":
            raise RuntimeError("Incomplete edit response")
        return json.loads(response.choices[0].message.content or "{}")

    def _complete(self, request: dict) -> ChatCompletion:
        # One token per serialized byte plus generous protocol and tool framing.
        input_bound = len(json.dumps(request).encode()) + 8192 + 128 * len(request["messages"])
        reserve = 3 * input_bound + 18 * request["max_completion_tokens"]
        remaining = self.deadline - time.monotonic()
        if self.calls >= self.call_limit or self._units + reserve > MAX_UNITS or remaining <= 0:
            status = "TimeExceeded" if remaining <= 0 else "LimitsExceeded"
            raise LimitsExceeded(
                {"role": "exit", "content": status, "extra": {"exit_status": status, "submission": ""}}
            )

        credential_file = os.environ.get("A7_API_KEY_FILE")
        credential = os.environ.get("OPENAI_API_KEY")
        if not credential and credential_file:
            credential = Path(credential_file).read_text(encoding="utf-8-sig").strip()
        if not credential:
            raise RuntimeError("Configure OPENAI_API_KEY or A7_API_KEY_FILE locally before a paid run")
        transaction = self.budget.reserve(self.case, self.phase, reserve)
        self.calls += 1
        self._units += reserve
        record = {"call": self.calls, "phase": self.phase, "reserved_usd": reserve / UNITS_PER_USD}
        charge = reserve
        try:
            with OpenAI(
                api_key=credential,
                base_url="https://api.openai.com/v1",
                http_client=httpx.Client(trust_env=True, follow_redirects=False),
                max_retries=0,
                timeout=min(60.0, remaining),
            ) as client:
                response = client.chat.completions.create(**request)
            usage = response.usage
            if usage is not None:
                charge = 3 * usage.prompt_tokens + 18 * usage.completion_tokens
                self.budget.settle(transaction, charge)
                record.update(input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens)
            record["finish_reason"] = response.choices[0].finish_reason
            record["status"] = "ok" if usage else "missing_usage"
            return response
        except Exception as error:
            # A failed or ambiguous request keeps its reservation. Never log provider text.
            record["status"] = type(error).__name__
            if getattr(error, "status_code", None):
                record["http_status"] = error.status_code
            raise RuntimeError(record["status"]) from None
        finally:
            self._units += charge - reserve
            self._last_cost = charge / UNITS_PER_USD
            record.update(cost_usd=self._last_cost, cumulative_usd=self.spent)
            with self.ledger.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record) + "\n")
