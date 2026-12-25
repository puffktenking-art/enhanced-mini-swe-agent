"""Direct-submission baseline for the test feedback experiment."""

import re

from minisweagent.agents.default import DefaultAgent

TEST_COMMAND = re.compile(
    r"(?i)\b(?:pytest|py\.test|unittest|nose2?|tox|nox|runtests(?:\.py)?|testthat|ctest|asv)\b|"
    r"\b(?:make|ninja|npm|pnpm|yarn|cargo|go|dotnet|gradle|mvn|uv)\s+(?:run\s+)?(?:test|check)\b|"
    r"\bmanage\.py\s+test\b|"
    r"\bpython(?:[23](?:\.\d+)?)?\s+(?:-\S+\s+)*(?:\S*/)?"
    r"(?:test_[^\s]+|[^\s]+_test\.py|repro[^\s]*\.py)\b"
)
READ_COMMAND = re.compile(r"^\s*(?:rg|grep|sed\s+-n|cat|head|tail|git\s+(?:show|diff|grep))\b[^\n;&|]*$")
INSTRUCTION = (
    "\n\nExperiment rule: inspect source and existing tests as text, edit the production code, "
    "then submit the patch directly. Do not execute tests, reproduction scripts, or behavioral "
    "checks of the edited code. Do not run pytest, unittest, tox, project test runners, or any "
    "equivalent through shell scripts or Python. You may inspect the diff before submitting. "
    "The independent evaluator will run tests only after submission, with no feedback to you."
)


class DirectSubmitAgent(DefaultAgent):
    def execute_actions(self, message: dict) -> list[dict]:
        outputs = []
        for action in message.get("extra", {}).get("actions", []):
            command = action["command"]
            if TEST_COMMAND.search(command) and not READ_COMMAND.fullmatch(command):
                outputs.append(
                    {
                        "output": "Command blocked by the experiment protocol. Submit without running tests or behavioral checks.",
                        "returncode": 125,
                        "exception_info": "",
                    }
                )
            else:
                outputs.append(self.env.execute(action))
        return self.add_messages(*self.model.format_observation_messages(message, outputs, self.get_template_vars()))
