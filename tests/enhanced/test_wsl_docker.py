import os

import pytest

from minisweagent.environments.wsl_docker import WslDockerEnvironment
from minisweagent.exceptions import Submitted


@pytest.mark.skipif(not os.getenv("MINI_TEST_DOCKER_IMAGE"), reason="Requires a cached WSL Docker image")
def test_wsl_preserves_multiline_commands_and_submission():
    env = WslDockerEnvironment(image=os.environ["MINI_TEST_DOCKER_IMAGE"], cwd="/testbed")
    try:
        result = env.execute({"command": "python - <<'PY'\nprint(\"literal `backticks` and 'quotes'\")\nPY"})
        assert result["returncode"] == 0
        assert result["output"].strip() == "literal `backticks` and 'quotes'"
        assert env.execute({"command": "exit 7"})["returncode"] == 7
        with pytest.raises(Submitted):
            env.execute({"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"})
    finally:
        env.cleanup()
