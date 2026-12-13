"""Run public behavior checks inside the unchanged V9 offline executor."""

import ast
import json
import subprocess
from pathlib import Path

from experiments.v9.probe import _error, _execute, validate
from minisweagent.environments.docker import DockerEnvironment

# The runner has already created and restricted its private scratch directory.
# Keep every directory lookup relative to a pinned descriptor, including reads after project code ran.
PRELUDE: str = r"""
def __fixture_helpers__():
    import builtins as b, os, stat, tempfile
    scratch = tempfile.gettempdir()
    if scratch != os.environ.get("HOME") or scratch != os.environ.get("TMPDIR"):
        raise b.PermissionError()
    root = tempfile.mkdtemp(dir=scratch)
    directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    base = os.open(root, directory)
    files = {}

    def stream(parts, write):
        fd = os.dup(base)
        try:
            for part in parts[:-1]:
                if write:
                    try:
                        os.mkdir(part, 0o700, dir_fd=fd)
                    except b.FileExistsError:
                        pass
                child = os.open(part, directory, dir_fd=fd)
                os.close(fd)
                fd = child
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY if write else os.O_RDONLY | os.O_NONBLOCK
            handle = os.open(parts[-1], flags | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            return os.fdopen(handle, "wb" if write else "rb")
        finally:
            os.close(fd)

    def fixture(name, text=""):
        if b.type(name) is not b.str or b.type(text) is not b.str or "\\" in name or ":" in name or "\0" in name:
            raise b.ValueError()
        parts = name.split("/")
        if b.any(p in ("", ".", "..") for p in parts):
            raise b.ValueError()
        path = root + "/" + name
        if path in files:
            raise b.ValueError()
        with stream(parts, True) as target:
            target.write(text.encode("utf-8"))
        files[path] = parts
        return path

    def contents(path):
        if b.type(path) is not b.str or path not in files:
            raise b.ValueError()
        with stream(files[path], False) as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise b.PermissionError()
            return source.read()

    return fixture, contents

fixture, contents = __fixture_helpers__()
del __fixture_helpers__
"""


def _observable(test: ast.expr) -> bool:
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and ast.dump(test.left) == ast.dump(test.comparators[0]):
        return False
    return any(isinstance(n, ast.Name) for n in ast.walk(test))


def validate_check(script: str, packages: set[str]) -> None:
    """Require a project call and an assertion on a nonconstant expression."""
    validate(script, packages)
    nodes = list(ast.walk(ast.parse(script)))
    imports = {
        alias.asname or alias.name.partition(".")[0]
        for node in nodes
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
        if (node.module if isinstance(node, ast.ImportFrom) else alias.name).partition(".")[0] in packages
    }
    if not any(
        isinstance(node, ast.Call) and any(isinstance(n, ast.Name) and n.id in imports for n in ast.walk(node.func))
        for node in nodes
    ):
        raise ValueError("Use an imported project API")
    if not any(isinstance(node, ast.Assert) and _observable(node.test) for node in nodes):
        raise ValueError("Assert an observable result")


def run_check(env: DockerEnvironment, script: str, packages: set[str], out: Path) -> dict:
    """Keep only V9's bounded diagnostics, with locations relative to the submitted check."""
    out.mkdir(parents=True, exist_ok=True)
    with (out / "probe.json").open("x", encoding="utf8") as stream:
        try:
            validate_check(script, packages)
            result = _execute(env, PRELUDE + script, packages)
            result["line"] = max(0, result["line"] - PRELUDE.count("\n"))
        except ValueError:
            result = _error("ValidationError")
        except subprocess.TimeoutExpired:
            result = _error("Timeout")
        except OSError:
            result = _error("ExecutionError")
        json.dump(result, stream, indent=2)
    return result
