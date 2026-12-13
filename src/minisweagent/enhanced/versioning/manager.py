import base64
import io
import json
import shlex
import time
import uuid
import zipfile
from dataclasses import asdict
from pathlib import Path

from minisweagent import Environment
from minisweagent.enhanced.contracts import PatchCandidate, RestoreResult, SnapshotRef
from minisweagent.enhanced.events import EventLog
from minisweagent.enhanced.patch.validator import PatchError, PatchPolicy
from minisweagent.enhanced.versioning import snapshot


class ContainerWorker:
    """Send data through the original env.execute. The model never supplies executable commands."""

    def __init__(self, env: Environment):
        self.env = env
        self.root = self.execute("mktemp -d /tmp/a7-worker-XXXXXXXX").strip()
        bundle = io.BytesIO()
        prefix = Path(__file__).resolve().parents[2]
        with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as archive:
            for package in ("minisweagent", "minisweagent/enhanced", "minisweagent/enhanced/versioning", "minisweagent/enhanced/patch"):
                archive.writestr(package + "/__init__.py", "")
            for module in ("enhanced/versioning/snapshot.py", "enhanced/patch/validator.py"):
                archive.write(prefix / module, "minisweagent/" + module)
            archive.writestr("__main__.py", "from minisweagent.enhanced.versioning.snapshot import main\nmain()\n")
        self.program = self.root + "/worker.pyz"
        self.upload(self.program, bundle.getvalue())

    def execute(self, command: str) -> str:
        result = self.env.execute({"command": command})
        if result.get("exception_info") or result["returncode"] != 0:
            raise PatchError("\n".join(filter(None, (result.get("output"), result.get("exception_info")))))
        return result["output"]

    def upload(self, path: str, data: bytes) -> None:
        # Each request gets its own name. Small chunks also work with Windows' process argument limit.
        encoded = base64.b64encode(data).decode("ascii")
        for offset in range(0, len(encoded), 8000):
            chunk = encoded[offset:offset + 8000]
            redirect = ">" if offset == 0 else ">>"
            self.execute(f"printf %s {shlex.quote(chunk)} | base64 -d {redirect} {shlex.quote(path)}")

    def __call__(self, request: dict):
        path = self.root + "/" + uuid.uuid4().hex + ".json"
        self.upload(path, json.dumps(request).encode())
        # Docker merges stderr into stdout. A warning from compile() must not corrupt the JSON reply.
        result = json.loads(self.execute(shlex.join(["python3", "-W", "ignore::SyntaxWarning", self.program, path])))
        if "error" in result:
            raise PatchError(result["error"])
        return result["value"]


class VersionManager:
    def __init__(self, source: str, *, events: EventLog, env: Environment | None = None,
                 parent: str | None = None, policy: PatchPolicy | None = None):
        self.events = events
        self._worker = ContainerWorker(env) if env is not None else snapshot.dispatch
        self.cwd = ""
        info = self._invoke("initialize", source=str(source), parent=parent, **asdict(policy or PatchPolicy()))
        self.cwd, self.base_revision = info["cwd"], info["base_revision"]
        self.events.record("task_checkout", **info)

    @classmethod
    def resume(cls, cwd: str, *, events: EventLog, env: Environment | None = None):
        manager = cls.__new__(cls)
        manager.events, manager.cwd = events, str(cwd)
        manager._worker = ContainerWorker(env) if env is not None else snapshot.dispatch
        info = manager._invoke("resume")
        manager.base_revision = info["base_revision"]
        events.record("task_resumed", cwd=manager.cwd, **info)
        return manager

    def _invoke(self, action: str, **args):
        start = time.monotonic()
        try:
            return self._worker({"action": action, "cwd": self.cwd, "args": args})
        except (PatchError, OSError, UnicodeError) as exc:
            self.events.record("version_error", operation=action, candidate_id=args.get("candidate_id"),
                               snapshot_id=args.get("snapshot_id"), error=str(exc))
            raise
        finally:
            self.events.record("version_call", operation=action, elapsed=time.monotonic() - start)

    def current(self) -> SnapshotRef:
        return SnapshotRef(**self._invoke("current"))

    def read(self, revision: str, path: str) -> str:
        return self._invoke("read", revision=revision, path=path)

    def validate(self, candidate: PatchCandidate) -> dict[str, str]:
        return self._invoke("validate", candidate_id=candidate.candidate_id,
                            base_revision=candidate.base_revision, diff=candidate.diff)

    def apply(self, candidate: PatchCandidate) -> SnapshotRef:
        ref = self.events.retain(candidate.diff, ".patch")
        result = SnapshotRef(**self._invoke("apply", candidate_id=candidate.candidate_id,
                                            base_revision=candidate.base_revision, diff=candidate.diff))
        self.events.record("apply", snapshot=asdict(result), parent=candidate.base_revision, diff_ref=ref, reason=candidate.reason)
        return result

    def restore(self, snapshot_id: str) -> RestoreResult:
        data = self._invoke("restore", snapshot_id=snapshot_id)
        result = RestoreResult(SnapshotRef(**data["snapshot"]), data["previous_revision"], data["verified"])
        self.events.record("restore", **asdict(result))
        return result

    def export(self, base_revision: str, snapshot_id: str) -> str:
        return self._invoke("export", base_revision=base_revision, snapshot_id=snapshot_id)
