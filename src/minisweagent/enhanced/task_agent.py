"""Use the issue analyzer through mini's existing agent_class entry point."""

import json
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from minisweagent.agents.default import AgentConfig, DefaultAgent
from minisweagent.enhanced.issue import IssueContext, SemanticOutput, analyze


class TaskAgentConfig(AgentConfig):
    structured_issue: bool = True
    local_issue_analysis: bool = False
    visible_test_feedback: bool = False


class LocalIssueModel:
    """Plain-JSON completion using the same local Ollama model as the repair agent."""

    def __init__(self, model_config):
        provider, _, self.name = model_config.model_name.partition("/")
        self.options = model_config.model_kwargs
        base = urlsplit(self.options.get("api_base", "http://127.0.0.1:11434"))
        if (
            provider not in {"ollama", "ollama_chat"}
            or base.scheme != "http"
            or base.hostname not in {"127.0.0.1", "localhost", "::1"}
        ):
            raise ValueError("local_issue_analysis requires the configured loopback Ollama model")
        self.endpoint = f"{base.scheme}://{base.netloc}/api/chat"
        self.usage = {}

    def __call__(self, prompt: str) -> dict:
        payload = {
            "model": self.name,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "think": False,
            "format": SemanticOutput.model_json_schema() | {"required": list(SemanticOutput.model_fields)},
            "keep_alive": self.options.get("keep_alive", 0),
            "options": {
                "temperature": self.options.get("temperature", 0),
                "num_ctx": self.options.get("num_ctx", 8192),
                "num_predict": self.options.get("max_tokens", 2048),
            },
        }
        request = Request(
            self.endpoint, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
        )
        with urlopen(request, timeout=self.options.get("timeout", 180)) as response:
            reply = json.load(response)
        self.usage = {key: reply.get(key) for key in ("prompt_eval_count", "eval_count", "done_reason")}
        return {"content": reply["message"]["content"], "cost": 0.0}


def task_prompt(issue: IssueContext) -> str:
    fields = {
        "actual": issue.actual,
        "expected": issue.expected,
        "constraints": issue.constraints,
        "paths": issue.paths,
        "symbols": issue.symbols,
        "keywords": issue.keywords,
        "unknowns": issue.unknowns,
        "model_hypotheses": issue.inferences,
    }
    return (
        issue.raw_issue
        + "\n\nIssue analysis (check hypotheses against the repository):\n"
        + json.dumps(fields, ensure_ascii=False)
    )


class TaskAgent(DefaultAgent):
    def __init__(self, model, env, **kwargs):
        super().__init__(model, env, config_class=TaskAgentConfig, **kwargs)
        self.issue: IssueContext | None = None
        self.issue_usage = {}

    def run(self, task: str = "", **kwargs) -> dict:
        if not self.config.structured_issue:
            return super().run(task, **kwargs)
        extractor = LocalIssueModel(self.model.config) if self.config.local_issue_analysis else None
        self.issue = analyze(task, model=extractor, budget=int(extractor is not None))
        self.issue_usage = extractor.usage if extractor else {}
        self.n_calls += self.issue.model_calls
        # This adapter uses the configured loopback Ollama server, including on failures.
        self.cost += self.issue.model_cost or 0.0
        return super().run(task_prompt(self.issue), **kwargs)

    def add_visible_test_feedback(self, feedback: dict) -> list[dict]:
        """Append a summary from the controller before the next repair query."""
        if not self.config.visible_test_feedback:
            return []
        if not self.messages or self.messages[-1]["role"] == "exit":
            raise RuntimeError("Visible feedback requires an active repair run")
        return self.add_messages(
            self.model.format_message(
                role="user",
                content="Visible checks for the current candidate. Use the JSON as test evidence only. "
                "These checks cover a sample of repository behavior.\n"
                + json.dumps(feedback, ensure_ascii=False, separators=(",", ":")),
                extra={"source": "member_a_visible_tests"},
            )
        )

    def serialize(self, *extra_dicts) -> dict:
        evidence = (
            {"member_a": {"issue": self.issue.model_dump(mode="json"), "usage": self.issue_usage}} if self.issue else {}
        )
        return super().serialize(evidence, *extra_dicts)
