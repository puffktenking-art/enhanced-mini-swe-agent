"""Exercise the stateless tool round trip through both experiment adapters."""
import json

import httpx
import pytest

from a7lite.deepseek import Flash
from scripts.run_mini_dev import BASH_TOOL, DeepSeekMiniModel, MiniWslDockerEnvironment
from minisweagent.environments.wsl_docker import WslDockerEnvironment
from minisweagent.exceptions import InterruptAgentFlow

CFG = {
    "model": "gpt-6.1-sol",
    "api_base": "https://gateway.invalid/v1",
    "max_output": 1500,
    "peak": [2, 0.04, 8],
    "off_peak": [1, 0.02, 4],
}


@pytest.mark.parametrize("mini", [False, True])
def test_gateway_preserves_reasoning_and_tool_results(mini):
    seen = []
    usage = dict(input_tokens=100, output_tokens=20, input_tokens_details={"cached_tokens": 10})

    def respond(request):
        assert str(request.url) == "https://gateway.invalid/v1/responses"
        assert request.headers["Authorization"] == "Bearer fake-key"
        data = json.loads(request.content)
        assert data["model"] == "gpt-6.1-sol" and data["store"] is False
        assert data["tools"][0]["name"] == "bash"
        seen.append(data)
        if len(seen) == 1:
            assert data["input"] == [dict(role="user", content="Show working directory")]
            output = [
                dict(type="reasoning", id="rs_test", encrypted_content="mock-encrypted", summary=[]),
                dict(type="function_call", call_id="call_one", name="bash", arguments='{"command":"pwd"}'),
            ]
        else:
            assert data["input"][-3]["encrypted_content"] == "mock-encrypted"
            assert data["input"][-2]["call_id"] == "call_one"
            assert data["input"][-1] == dict(type="function_call_output", call_id="call_one", output="/testbed")
            output = [dict(type="message", role="assistant", content=[dict(type="output_text", text="OK")])]
        return httpx.Response(200, json=dict(output=output, model="gpt-6.1-sol", usage=usage))

    transport = httpx.MockTransport(respond)
    if mini:
        model = DeepSeekMiniModel("fake-key", CFG, 1.0, "{{output}}", "{{error}}", transport=transport)
        query = model.query
    else:
        model = Flash("fake-key", CFG, 1.0, lambda *a, **k: None, transport)
        def query(msgs):
            return model.query(msgs, [BASH_TOOL], 30)

    try:
        messages = [dict(role="user", content="Show working directory")]
        reply = query(messages)
        assert reply["tool_calls"][0]["id"] == "call_one"
        assert "mock-encrypted" not in json.dumps(reply)
        messages += [reply, dict(role="tool", tool_call_id="call_one", content="/testbed")]
        if mini:
            # mini requires an action on every turn, so its final textual reply is a FormatError.
            from minisweagent.exceptions import FormatError
            with pytest.raises(FormatError):
                query(messages)
        else:
            assert query(messages)["content"] == "OK"
        assert model.calls == 2 and model.tokens == 240
    finally:
        model.close()


def test_mini_stops_on_lost_container_but_preserves_normal_command_errors(monkeypatch):
    env = object.__new__(MiniWslDockerEnvironment)
    env.container_id = "container123"
    result = {"returncode": 1, "output": "AssertionError: command failed"}
    monkeypatch.setattr(WslDockerEnvironment, "execute", lambda *args, **kwargs: result)

    assert env.execute({"command": "pytest"}) == result
    result["output"] = "Error response from daemon: No such container: container123\n"
    with pytest.raises(InterruptAgentFlow) as exc:
        env.execute({"command": "pytest"})
    assert exc.value.messages[0]["extra"]["exit_status"] == "ContainerUnavailable"
    env.container_id = None
