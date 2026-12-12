"""Bounded differential validation in an isolated base checkout."""

import ast
import hashlib
import inspect
import json
import re
import shlex
import uuid
from pathlib import Path

from .failure_routing import repository_path


def test_argv(command: str) -> list[str]:
    command = command.removeprefix("# B46_TEST\n").strip()
    if any(c in command for c in "\n;&|<>`$") or command.count("'") % 2 or command.count('"') % 2:
        return []
    args = shlex.split(command)
    if not args:
        return []
    executable = Path(args[0]).name
    allowed = executable in {"pytest", "py.test"} or (
        re.fullmatch(r"python(?:3(?:\.\d+)?)?(?:\.exe)?", executable) and (
            args[1:3] in [["-m", "pytest"], ["-m", "unittest"]] or len(args) > 1 and args[1].endswith(".py")))
    return args if allowed else []


def verification_files(root: Path, command: str, changed: dict) -> dict:
    files = {p: text for p, text in changed.items() if re.search(r"(?:^|/)(?:tests?/|(?:test|repro|check)[\w-]*\.py$)", p)}
    args = test_argv(command)
    if len(args) > 1 and args[1].endswith(".py"):
        name = repository_path(args[1], str(root))
        if name and (root / name).is_file():
            files[name] = (root / name).read_text(encoding="utf-8")
    return files


def input_hash(files: dict) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def test_passed(result: dict) -> bool:
    return result["returncode"] == 0 and not re.search(
        r"\b(?:[1-9]\d* (?:failed|errors?)|no tests ran|Ran 0 tests|collected 0 items)\b", result["output"])


def meaningful_test(command: str, output: str, files: dict) -> bool:
    args = test_argv(command)
    if not args:
        return False
    if re.search(r"\b[1-9]\d* passed\b|\bRan [1-9]\d* tests?\b", output):
        return True
    if len(args) > 1 and args[1].endswith(".py"):
        code = next((v for k, v in files.items() if k == args[1].replace("\\", "/")), None)
        if code:
            return any(isinstance(n, ast.Assert) for n in ast.walk(ast.parse(code)))
    return False


def suspected_environment(output: str) -> bool:
    return bool(re.search(r"(?:Unicode(?:Encode|Decode)Error|ModuleNotFoundError|"
                          r"(?:Connection|SSLCertVerification|Proxy)Error|No space left on device|"
                          r"Temporary failure in name resolution)", output))


def failure_signature(output: str) -> tuple:
    errors = re.findall(r"^\s*(?:E\s+)?([\w.]+(?:Error|Exception):[^\n]*)", output, re.MULTILINE)
    identities = sorted(set(re.findall(r"^(?:FAILED|ERROR)\s+(\S+)", output, re.MULTILINE)))
    return tuple(sorted(set(errors))), tuple(identities)


def same_failure(before: dict, after: dict) -> bool:
    signature = failure_signature(after["output"])
    return not test_passed(before) and not test_passed(after) and bool(signature[0]) and signature == failure_signature(before["output"])


def mentions_checkout_path(output: str, checkout: str) -> bool:
    path = re.escape(checkout.replace("\\", "/").rstrip("/") + "/")
    return bool(re.search(r"(?<![\w./-])" + path, output.replace("\\", "/")))


def _run_base(spec):
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    original = Path.cwd().resolve()
    base = original.parent / spec["name"]
    # This function is also executed inside Python 3.6 benchmark images.
    subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", str(original), str(base)],  # noqa: UP022
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(["git", "checkout", "--quiet", "--detach", spec["revision"]], cwd=base,  # noqa: UP022
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for name, text in spec["files"].items():
        target = (base / name).resolve()
        if base.resolve() not in target.parents or ".git" in target.parts or target.is_symlink():
            raise ValueError("Unsafe verification path")
        if text is None:
            if target.exists():
                target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(base), str(base / "src")])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(spec["argv"], cwd=base, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            encoding="utf-8", errors="replace", timeout=spec["timeout"])
    text = result.stdout.replace(str(base), "<BASE>").replace(str(base).replace("\\", "/"), "<BASE>")
    # An editable-install redirect to the active checkout invalidates the comparison.
    leaked = mentions_checkout_path(text, str(original))
    print("B46_BASE_RESULT=" + json.dumps({"returncode": result.returncode, "output": text[-18000:],
                                         "workspace": str(base), "source_isolated": not leaked,
                                         "python_version": sys.version.split()[0]}))


def compare_base(env, revision: str, command: str, files: dict) -> dict:
    args = test_argv(command)
    if not args or any(arg.startswith(("/", "..")) or re.match(r"^[A-Za-z]:", arg) for arg in args):
        return {"status": "unavailable", "reason": "Use a standalone test command with repository-relative paths."}
    spec = {"argv": args, "files": files, "revision": revision, "name": "b46-original-" + uuid.uuid4().hex[:12],
            "timeout": min(30, env.config.timeout)}
    script = "import re\n" + inspect.getsource(mentions_checkout_path) + "\n" + inspect.getsource(_run_base)
    script += "\n_run_base(" + repr(spec) + ")\n"
    result = env.execute({"command": "python - <<'B46_BASE'\n" + script + "B46_BASE"}, timeout=env.config.timeout + 30)
    lines = [s for s in result["output"].splitlines() if s.startswith("B46_BASE_RESULT=")]
    if result["returncode"] or not lines:
        return {"status": "unavailable", "reason": "Base verification could not finish; it is not a patch failure.",
                "diagnostic": result["output"][-2000:]}
    outcome = json.loads(lines[-1].split("=", 1)[1])
    return {"status": "compared" if outcome["source_isolated"] else "unavailable", "result": outcome,
            "command": command, "revision": revision, "test_input_hash": input_hash(files)}
