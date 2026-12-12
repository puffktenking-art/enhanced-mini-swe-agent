import os

import pytest

from minisweagent.environments.wsl_docker import WslDockerEnvironment
from minisweagent.exceptions import Submitted


@pytest.mark.skipif(not os.getenv("MINI_TEST_DOCKER_IMAGE"), reason="Requires a cached WSL Docker image")
def test_wsl_preserves_multiline_commands_and_submission():
    env = WslDockerEnvironment(
        image=os.environ["MINI_TEST_DOCKER_IMAGE"],
        distribution=os.getenv("MINI_TEST_WSL_DISTRIBUTION", "docker-d"),
        run_args=["--rm", "--network=none"],
        cwd="/testbed",
    )
    try:
        result = env.execute({"command": "python - <<'PY'\nprint(\"literal `backticks` and 'quotes'\")\nPY"})
        assert result["returncode"] == 0
        assert result["output"].strip() == "literal `backticks` and 'quotes'"
        failure = env.execute({"command": "echo expected-error >&2; exit 7"})
        assert failure["returncode"] == 7
        assert failure["output"].strip() == "expected-error"
        with pytest.raises(Submitted):
            env.execute({"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"})
    finally:
        env.cleanup()
