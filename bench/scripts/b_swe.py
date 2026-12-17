"""Windows host adapter for the upstream SWE-agent with a persistent, isolated Bash session."""

import io
import json
import queue
import re
import shlex
import subprocess
import tarfile
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import sweagent
import yaml
from b_budget import MAX_OUTPUT, MODEL, USD, LimitReached, PaidClient, ProviderError
from b_runtime import pipe
from sweagent.agent.agents import DefaultAgent, DefaultAgentConfig
from sweagent.agent.models import InstanceCostLimitExceededError, LiteLLMModel
from sweagent.agent.problem_statement import TextProblemStatement
from sweagent.tools.tools import ToolHandler
from swerex.exceptions import CommandTimeoutError

SWE_COMMIT = "3ea751c087f32b16e039a2233dd6eefecef325d5"
BUNDLES = {"registry", "edit_anthropic", "review_on_submit_m"}


def copy_files(env, target: str, files: list[tuple[Path, str]], *, text: bool) -> None:
    archive = io.BytesIO()
    with tarfile.open(mode="w", fileobj=archive) as stream:
        for source, name in files:
            if source.is_symlink() or ".." in name.split("/") or name.startswith("/"):
                raise ValueError("Unexpected tool path")
            data = source.read_bytes()
            if text:
                data = data.replace(b"\r\n", b"\n")
            item = tarfile.TarInfo(name)
            item.mode = 0o755 if name.startswith("bin/") else 0o644
            item.size = len(data)
            stream.addfile(item, io.BytesIO(data))
    cmd = f"mkdir -p {shlex.quote(target)} && tar -xf - -C {shlex.quote(target)}"
    result = pipe(env, ["bash", "-c", cmd], archive.getvalue())
    if result["returncode"]:
        raise RuntimeError(result["output"][-400:])


class BashSession:
    """Expose the SWEEnv operations the stock tool handler uses. No host mounts or forwarded keys."""

    name = "isolated-docker"
    repo = SimpleNamespace(repo_name="testbed")

    def __init__(self, env, wheels: Path):
        self.env = env
        self.deployment = self.runtime = self
        self._lines = queue.Queue()
        self.shell = None
        self.wheels = wheels
        self.filemap = False

    def __enter__(self):
        result = self.env.execute({"command": "python -c 'import sys; print(\"cp%d%d\" % sys.version_info[:2])'"})
        abi = result["output"].strip()
        if not re.fullmatch(r"cp3\d{1,2}", abi):
            raise RuntimeError("Could not establish container Python ABI")
        files = [(p, p.name) for p in self.wheels.glob(f"tree_sitter*-{abi}-*x86_64.whl")]
        if files:
            copy_files(self.env, "/tmp/swe-wheels", files, text=False)
        cmd = ["docker", "exec", "-i", "-w", "/testbed"]
        variables = {
            "BASH_ENV": "/root/.bashrc",
            "ROOT": "/testbed",
            "PIP_NO_INDEX": "1",
            "PIP_FIND_LINKS": "/tmp/swe-wheels",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PAGER": "cat",
        }
        if "HTTPBIN_URL" in self.env.config.env:
            variables["HTTPBIN_URL"] = self.env.config.env["HTTPBIN_URL"]
        for k, v in variables.items():
            cmd.extend(["-e", f"{k}={v}"])
        self.shell = subprocess.Popen(
            [*cmd, self.env.container_id, "bash", "--noprofile", "--norc"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        return self

    def _read(self):
        for line in iter(self.shell.stdout.readline, b""):
            self._lines.put(line)
        self._lines.put(None)

    def __exit__(self, *args):
        try:
            self.shell.stdin.close()
        except BrokenPipeError:
            pass
        if self.shell.poll() is None:
            self.shell.terminate()
        try:
            self.shell.wait(timeout=12)
        except subprocess.TimeoutExpired:
            self.shell.kill()
            self.shell.wait()
        self.reader.join(timeout=3)
        self.shell.stdout.close()

    def communicate(self, input: str, *, check="ignore", timeout=90, **kwargs) -> str:
        if not input.strip():
            return ""
        marker = uuid.uuid4().hex
        command = "eval -- " + shlex.quote(input) + " </dev/null\n" + r"printf '\n" + marker + r"%s\n' $?" + "\n"
        try:
            self.shell.stdin.write(command.encode())
            self.shell.stdin.flush()
        except BrokenPipeError:
            raise CommandTimeoutError("Bash session closed while sending a command") from None
        end = time.monotonic() + timeout
        lines = []
        while True:
            try:
                line = self._lines.get(timeout=max(0, end - time.monotonic()))
            except queue.Empty:
                self.shell.terminate()
                raise CommandTimeoutError("Bash command timed out") from None
            if line is None:
                raise CommandTimeoutError("Bash session terminated before returning a status")
            if line.startswith(marker.encode()):
                status = int(line[len(marker) :].strip())
                break
            lines.append(line)
        output = b"".join(lines).removesuffix(b"\n").decode("utf-8", "replace")
        if status and check in (True, "raise"):
            raise RuntimeError(f"Container command exited with {status}. {output[-500:]}")
        return output

    def set_env_variables(self, variables: dict):
        if any(not re.fullmatch("[A-Z_][A-Z0-9_]*", k) for k in variables):
            raise ValueError("Invalid environment variable name")
        self.communicate("\n".join(f"export {k}={shlex.quote(str(v))}" for k, v in variables.items()), check=True)

    def write_file(self, path, content):
        result = pipe(self.env, ["bash", "-c", 'cat > "$1"', "_", str(path)], content.encode())
        if result["returncode"]:
            raise RuntimeError("Cannot write container tool state")

    def read_file(self, path, **kwargs):
        result = pipe(self.env, ["cat", "--", str(path)], b"")
        if result["returncode"]:
            raise FileNotFoundError(str(path))
        return result["output"]

    def execute_command(self, command, *, check, cwd):
        if str(cwd) != "/testbed":
            raise ValueError("Unexpected submission root")
        result = pipe(self.env, ["bash", "-c", command], b"")
        if check and result["returncode"]:
            raise RuntimeError("Could not collect automatic submission")
        return result

    async def upload(self, request):
        path = Path(request.source_path).resolve()
        if (
            path.parent != sweagent.TOOLS_DIR.resolve()
            or path.name not in BUNDLES
            or str(request.target_path) != f"/root/tools/{path.name}"
        ):
            raise ValueError("Unexpected bundle")
        files = [
            (f, f.relative_to(path).as_posix()) for f in path.rglob("*") if f.is_file() and "__pycache__" not in f.parts
        ]
        copy_files(self.env, str(request.target_path), files, text=True)

    async def execute(self, request):
        if not isinstance(request.command, str) or not request.command.startswith("which "):
            raise ValueError("Only tool discovery is available through this channel")
        return self.communicate(request.command, check=True)

    async def is_alive(self, timeout):
        return self.env.container_id is not None

    def interrupt_session(self):
        raise CommandTimeoutError("Terminated timed-out session")


class BudgetModel(LiteLLMModel):
    def __init__(self, config, tools, client: PaidClient | None, seconds: int):
        super().__init__(config, tools)
        self.client = client
        self.until = time.monotonic() + seconds
        self.failure = None

    def query(self, history, n=1, temperature=None):
        if n != 1:
            raise ValueError("Expected a single completion")
        if self.stats.api_calls >= self.config.per_instance_call_limit or time.monotonic() >= self.until:
            raise InstanceCostLimitExceededError("Shared call or time limit reached")
        if not self.client:
            from b_budget import body_for

            body_for(self._history_to_messages(history), self.tools.tools)
            scripted = [
                ("bash", {"command": "printf '%s\\n' '# isolated smoke' > b_smoke.py"}),
                ("str_replace_editor", {"command": "view", "path": "/testbed/b_smoke.py"}),
                ("submit", {}),
                ("submit", {}),
            ]
            name, args = scripted[self.stats.api_calls]
            self._update_stats(input_tokens=0, output_tokens=0, cost=0)
            return {
                "message": "",
                "tool_calls": [
                    {
                        "id": f"call_{self.stats.api_calls}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                ],
            }
        try:
            result = self.client.complete(self._history_to_messages(history), self.tools.tools)
        except LimitReached as exc:
            raise InstanceCostLimitExceededError(str(exc)) from None
        except ProviderError as exc:
            self.failure = exc
            raise
        msg = result["choices"][0]["message"]
        usage = result["usage"]
        self._update_stats(
            input_tokens=usage["prompt_tokens"], output_tokens=usage["completion_tokens"], cost=self.client.last_cost
        )
        return {"message": msg.get("content") or "", "tool_calls": msg.get("tool_calls") or []}


class Upstream:
    """Keep upstream templates, history, tool execution, review-on-submit and termination behavior."""

    def __init__(self, stack, env, client, task, dest, wheels, steps, seconds, limit):
        if sweagent.get_agent_commit_hash() != SWE_COMMIT:
            raise ValueError("SWE-agent commit drift")
        options = yaml.safe_load((sweagent.CONFIG_DIR / "default.yaml").read_text(encoding="utf-8"))["agent"]
        for bundle in options["tools"]["bundles"]:
            bundle["path"] = str(sweagent.REPO_ROOT / bundle["path"])
        options["model"] = {
            "name": "openai/" + MODEL,
            "temperature": 0,
            "per_instance_cost_limit": limit / USD,
            "per_instance_call_limit": steps,
            "max_output_tokens": MAX_OUTPUT,
        }
        config = DefaultAgentConfig.model_validate(options)
        if {b.path.name for b in config.tools.bundles} != BUNDLES or config.tools.propagate_env_variables:
            raise ValueError("Expected upstream offline toolset")
        model = BudgetModel(config.model, config.tools, client, seconds)
        self.agent = DefaultAgent(
            templates=config.templates,
            tools=ToolHandler(config.tools),
            history_processors=config.history_processors,
            model=model,
            max_requeries=config.max_requeries,
            action_sampler_config=config.action_sampler,
        )
        self.env = stack.enter_context(BashSession(env, wheels))
        self.dest, self.task = dest, task
        self.n_calls = 0
        self.info = {}

    def run(self, issue):
        statement = TextProblemStatement(text=issue, id=self.task["instance_id"])
        answer = self.agent.run(self.env, statement, self.dest)
        if self.agent.model.failure:
            raise self.agent.model.failure
        self.n_calls = self.agent.model.stats.api_calls
        if not self.n_calls or answer.info.get("exit_status") == "exit_error":
            raise RuntimeError("The upstream adapter failed before a valid trial could be recorded")
        try:
            filemap = (
                self.env.communicate("python -c 'import tree_sitter_languages;print(1)' 2>/dev/null || true").strip() == "1"
            )
        except (BrokenPipeError, CommandTimeoutError):
            filemap = None
        self.info = {
            "swe_commit": SWE_COMMIT,
            "filemap": filemap,
            "version": sweagent.__version__,
            "model_stats": answer.info.get("model_stats", {}),
        }
        if not self.agent.model.client:
            if self.n_calls != 4 or "# isolated smoke" not in self.agent.trajectory[1]["observation"]:
                raise ValueError("SWE-agent editor or review-on-submit failed its smoke test")
        return answer.info

    def serialize(self):
        return {"info": self.info}
