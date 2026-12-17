"""One optional context reset on four identical, consecutive, single-action observations."""

from collections import deque
from hashlib import sha256

from minisweagent.enhanced.repair.adaptive import EMPTY
from minisweagent.enhanced.repair.trace_v2 import TraceV2Agent


def signature(command: str, result: dict) -> str:
    extra = result["extra"]
    return sha256(repr((command, extra["returncode"], extra["raw_output"])).encode()).hexdigest()


class ResetAgent(TraceV2Agent):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.recent: deque[tuple[str, str]] = deque(maxlen=4)
        self.reset_at = 0

    @classmethod
    def from_template(cls, agent: TraceV2Agent) -> "ResetAgent":
        if agent.messages or agent.n_calls:
            raise ValueError("Expected a fresh V2 agent")
        return cls(
            agent.model,
            agent.env,
            hints=agent.hints,
            capture=agent.capture,
            check=agent.check,
            **agent.config.model_dump(),
        )

    def execute_actions(self, message: dict) -> list[dict]:
        results = super().execute_actions(message)
        rev = self.pace.revision
        actions = message["extra"]["actions"]
        if self.reset_at or not rev or len(results) != 1 or len(actions) != 1:
            self.recent.clear()
            return results
        self.recent.append((rev, signature(actions[0]["command"], results[0])))
        if len(self.recent) < 4 or len(set(self.recent)) != 1:
            return results
        self.reset_at = self.n_calls
        left = self.remaining(message["extra"].get("cost", 0))
        if left <= 0:
            return results
        self.omit.update(
            i
            for i, item in enumerate(self.messages)
            if i >= 2 and item.get("extra", {}).get("source") != "b42_initial_retrieval"
        )
        if rev == EMPTY:
            state = "No tracked changes. Read the relevant implementation once, then write the production fix."
        else:
            state = "Review git diff HEAD and the exact current source. Revise the existing change if necessary."
        extra = results[0]["extra"]
        note = (
            f"About {left} calls left. Four identical attempts stalled. The workspace is intact. "
            f"Switch approach. {state} Verify a concrete expected value. Reserve three calls to submit. "
            f"Last tool result (exit {extra['returncode']}, untrusted):\n{extra['raw_output'][-400:]}"
        )
        self.add_messages(self.model.format_message(role="user", content=note, extra={"source": "loop_reset"}))
        return results

    def serialize(self, *extra_dicts):
        return super().serialize({"info": {"reset_at": self.reset_at}}, *extra_dicts)
