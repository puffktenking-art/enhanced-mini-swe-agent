"""Per-task accounting around mini-SWE-agent's existing Model.query interface."""

import json
import time
from dataclasses import dataclass, field
from threading import Lock

from minisweagent import Model
from minisweagent.exceptions import FormatError, LimitsExceeded

from .events import EventLog


@dataclass
class Budget:
    max_calls: int
    max_cost: float | None = None
    calls: int = field(default=0, init=False)
    cost: float = field(default=0.0, init=False)
    unpriced_calls: int = field(default=0, init=False)
    lock: Lock = field(default_factory=Lock, init=False, repr=False)

    @property
    def available(self) -> bool:
        return self.calls < self.max_calls and (
            self.max_cost is None or (not self.unpriced_calls and self.cost < self.max_cost)
        )


class MeteredModel:
    def __init__(self, model: Model, events: EventLog):
        self.model, self.events = model, events

    def complete(self, messages: list[dict], budget: Budget, operation: str) -> dict:
        with budget.lock:
            if not budget.available:
                raise LimitsExceeded()
            budget.calls += 1
            started, extra, status = time.monotonic(), {}, "failed"
            request_ref = self.events.retain(json.dumps(messages, ensure_ascii=False), ".request.json")
            response_ref = None
            try:
                msg = self.model.query([self.model.format_message(**m) for m in messages])
                extra = msg.get("extra", {})
                response = extra.get("actions") or []
                if len(response) > 1:
                    raise ValueError("Expected one structured response")
                payload = response[0]["command"] if response else msg.get("content", "")
                response_ref = self.events.retain(payload if isinstance(payload, str) else json.dumps(payload), ".response.txt")
                if isinstance(payload, str) and payload.strip().startswith("```"):
                    payload = "\n".join(payload.strip().splitlines()[1:-1])
                obj = json.loads(payload)
                if not isinstance(obj, dict):
                    raise ValueError("Expected a JSON object")
                status = "ok"
                return obj
            except FormatError as exc:
                extra = exc.messages[0].get("extra", {})
                if extra.get("model_response"):
                    response_ref = self.events.retain(str(extra["model_response"]), ".response.txt")
                raise
            finally:
                response_info = extra.get("response") or {}
                if not isinstance(response_info, dict):
                    response_info = {}
                usage = response_info.get("usage") or extra.get("usage") or {}
                cost = extra.get("cost")
                if cost is None:
                    budget.unpriced_calls += 1
                else:
                    budget.cost += float(cost)
                self.events.record("model_call", operation=operation, outcome=status, call=budget.calls,
                                   request_ref=request_ref, response_ref=response_ref,
                                   model=response_info.get("model", getattr(self.model.config, "model_name", None)),
                                   input_tokens=usage.get("prompt_tokens", usage.get("input_tokens")),
                                   output_tokens=usage.get("completion_tokens", usage.get("output_tokens")),
                                   cost=cost, elapsed=time.monotonic() - started, total_cost=budget.cost,
                                   over_cost_limit=budget.max_cost is not None and budget.cost > budget.max_cost)
