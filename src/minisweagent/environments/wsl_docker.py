"""Windows host adapter: commands travel on stdin to Docker in WSL."""

import subprocess
import uuid

from minisweagent.environments.docker import DockerEnvironment


class WslDockerEnvironment(DockerEnvironment):
    def __init__(self, *, distribution: str = "docker-d", **kwargs):
        self.distribution = distribution
        super().__init__(**kwargs)

    def _docker(self, *args: str) -> list[str]:
        return ["wsl.exe", "-d", self.distribution, "--", "docker", *args]

    def _start_container(self):
        result = subprocess.run(
            self._docker("run", "-d", "--pull=never", "--name", f"mini-b42-{uuid.uuid4().hex[:8]}",
                         "-w", self.config.cwd, *self.config.run_args,
                         self.config.image, "sleep", self.config.container_timeout),
            capture_output=True, check=True, timeout=self.config.pull_timeout,
        )
        self.container_id = result.stdout.decode("ascii").strip()

    def execute(self, action: dict, cwd: str = "", *, timeout: int | None = None) -> dict:
        assert self.container_id
        args = ["exec", "-i", "-w", cwd or self.config.cwd]
        for key, value in self.config.env.items():
            args.extend(["-e", f"{key}={value}"])
        # Merge the command streams inside Bash. wsl.exe also emits UTF-16 startup warnings on stderr.
        result = subprocess.run(
            self._docker(*args, self.container_id, "timeout", str(timeout or self.config.timeout), "bash", "-s"),
            input=("exec 2>&1\n" + action.get("command", "").replace("\r\n", "\n") + "\n").encode("utf-8"),
            capture_output=True, timeout=(timeout or self.config.timeout) + 30,
        )
        diagnostic = result.stderr if result.returncode else b""
        encoding = "utf-16-le" if b"\x00" in diagnostic[:40] else "utf-8"
        output = {"output": result.stdout.decode("utf-8", errors="replace"),
                  "returncode": result.returncode, "exception_info": diagnostic.decode(encoding, errors="replace")}
        self._check_finished(output)
        return output

    def cleanup(self):
        if getattr(self, "container_id", None):
            subprocess.run(self._docker("rm", "-f", self.container_id), capture_output=True, timeout=60)
            self.container_id = None
