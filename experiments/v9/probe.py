"""Run short generated Python assertions in a disposable offline Linux task container."""

import ast
import json
import re
import subprocess
from pathlib import Path
from uuid import uuid4

from minisweagent.environments.docker import DockerEnvironment

_MODULES = frozenset(
    "numpy pandas scipy math cmath statistics decimal fractions datetime zoneinfo pytz collections "
    "itertools functools operator re string textwrap copy typing dataclasses enum json base64 "
    "warnings contextlib".split()
)
_LIMITED = {
    "io": {"StringIO", "BytesIO"},
    "pytest": {"raises", "approx"},
    "logging": {"getLogger", "StreamHandler", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"},
}
_FORBIDDEN = frozenset(
    "os sys builtins importlib subprocess socket requests urllib http shutil tempfile pathlib posix "
    "ctypes ctypeslib multiprocessing threading inspect traceback pickle marshal codecs signal resource "
    "open input breakpoint help exit quit eval exec compile globals locals vars dir getattr setattr "
    "delattr hasattr attrgetter methodcaller format_map f_globals f_locals f_back f_code tb_frame "
    "gi_frame cr_frame ag_frame environ getenv putenv popen system fork spawn runpy loader "
    "loadtxt savetxt genfromtxt fromfile tofile memmap save savez savez_compressed load_library "
    "to_csv to_excel to_pickle to_parquet to_feather to_sql to_hdf to_clipboard to_stata to_xml "
    "to_json to_html to_markdown to_latex DataSource open_memmap loadmat savemat "
    "ExcelFile ExcelWriter HDFStore FileHandler write_text write_bytes unlink mkdir rmdir touch "
    "chmod chdir walk listdir glob rglob scandir connect urlopen request".split()
)


def _name(name: str) -> None:
    if name.startswith("__") and name not in {"__name__", "__init__", "__version__"}:
        raise ValueError("Introspection is unavailable")
    if name.lstrip("_") in _FORBIDDEN or name.startswith("read_"):
        raise ValueError("Unsupported operation")


def validate(script: str, packages: set[str]) -> None:
    """Reject unsafe syntax before Docker starts. Kernel policy also applies to native extensions."""
    if not isinstance(script, str) or not 0 < len(script) <= 6000:
        raise ValueError("Expected a Python script of at most 6000 characters")
    for package in packages:
        if not re.fullmatch("[A-Za-z][A-Za-z0-9_]*", package):
            raise ValueError("Expected top-level Python package names")
        _name(package)
    try:
        tree = ast.parse(script)
        compile(tree, "<probe>", "exec")
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        raise ValueError("Invalid Python syntax") from None

    limited = {}
    numpy = set()
    allowed = _MODULES | packages | _LIMITED.keys()
    seen_assert = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert):
            seen_assert = True
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                module = node.module if isinstance(node, ast.ImportFrom) else alias.name
                if not module or getattr(node, "level", 0) or alias.name == "*":
                    raise ValueError("Only explicit absolute imports are allowed")
                root = module.split(".")[0]
                if root not in allowed:
                    raise ValueError("Unsupported module")
                for part in (*module.split("."), alias.name, alias.asname or ""):
                    _name(part)
                if root == "numpy":
                    if alias.name == "load":
                        raise ValueError("File loading is unavailable")
                    numpy.add(alias.asname or alias.name.split(".")[0])
                if root in _LIMITED:
                    if module != root or isinstance(node, ast.ImportFrom) and alias.name not in _LIMITED[root]:
                        raise ValueError("Unsupported helper")
                    if isinstance(node, ast.Import):
                        limited[alias.asname or root] = _LIMITED[root]
        if isinstance(node, ast.Name):
            _name(node.id)
        if isinstance(node, ast.Attribute):
            _name(node.attr)
    if not seen_assert:
        raise ValueError("The probe must contain an assert")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "load":
            base = node.value
            while isinstance(base, ast.Attribute):
                base = base.value
            if isinstance(base, ast.Name) and base.id in numpy:
                raise ValueError("File loading is unavailable")
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in limited:
            if node.attr not in limited[node.value.id]:
                raise ValueError("Unsupported helper")
        elif any(isinstance(child, ast.Name) and child.id in limited for child in ast.iter_child_nodes(node)):
            raise ValueError("Helper modules may only be used directly")


# This string is only executed inside the existing, disposable x86_64 Linux container.
# No script, assertion message, stdout, stderr, exception text or traceback is sent back.
_RUNNER = r"""
import ast, ctypes, json, os, sys, tempfile
result_fd = os.dup(1)
with open("/dev/null", "wb") as sink:
    os.dup2(sink.fileno(), 1)
    os.dup2(sink.fileno(), 2)

def restrict(scratch):
    # Landlock ABI 3 handles all filesystem actions through TRUNCATE. No execute
    # permission is granted. A missing kernel feature must fail closed.
    libc = ctypes.CDLL(None)
    def checked(value):
        if value < 0:
            raise PermissionError()
        return value

    if checked(libc.syscall(444, 0, 0, 1)) < 3:
        raise PermissionError()
    mask = ctypes.c_uint64((1 << 15) - 1)
    rules = checked(libc.syscall(444, ctypes.byref(mask), ctypes.sizeof(mask), 0))
    def allow(path, access):
        if os.path.exists(path):
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            entry = (ctypes.c_uint64 * 2)(access, fd)
            checked(libc.syscall(445, rules, 1, ctypes.byref(entry), 0))
            os.close(fd)

    read_file, read_dir = 4, 8
    for path in ("/opt/miniconda3/envs/testbed", "/lib", "/lib64", "/usr/lib", "/usr/local/lib", "/usr/share"):
        allow(path, read_file | read_dir)
    for path in ("/dev/urandom", "/etc/localtime", "/etc/timezone", "/etc/ld.so.cache"):
        allow(path, read_file)
    for base in ("/testbed", "/testbed/src"):
        allow(base, read_dir)
        for package in packages:
            for suffix in ("", ".egg-info"):
                folder = os.path.join(base, package + suffix)
                if folder == os.path.realpath(folder) and os.path.isdir(folder):
                    allow(folder, read_file | read_dir)
    allow(scratch, mask.value & ~1)
    checked(libc.prctl(38, 1, 0, 0, 0))  # PR_SET_NO_NEW_PRIVS
    checked(libc.syscall(446, rules, 0))
    os.close(rules)

def audit(event, args):
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.fork",
                         "os.system", "os.posix_spawn", "os.kill", "os.setuid")):
        raise PermissionError()

hits = 0
def hit():
    global hits
    hits += 1

class CountAssertions(ast.NodeTransformer):
    def visit_Assert(self, node):
        return [node, ast.copy_location(ast.Expr(ast.Call(ast.Name("__probe_hit__", ast.Load()), [], [])), node)]

status, line, reason = "probe_error", 0, "NoAssertion"
try:
    scratch = tempfile.mkdtemp()
    os.environ.update(HOME=scratch, TMPDIR=scratch, MPLCONFIGDIR=scratch)
    tempfile.tempdir = scratch
    restrict(scratch)
    sys.addaudithook(audit)
    sys.path[:0] = ["/testbed", "/testbed/src"]
    tree = CountAssertions().visit(ast.parse(script, "<probe>"))
    code = compile(ast.fix_missing_locations(tree), "<probe>", "exec")
    exec(code, {"__name__": "__main__", "__probe_hit__": hit})
    if hits:
        status, reason = "passed", ""
except BaseException as exc:
    reason = type(exc).__name__
    tb = exc.__traceback__
    while tb:
        if tb.tb_frame.f_code.co_filename == "<probe>":
            line = tb.tb_lineno
            if not tb.tb_next and type(exc) is AssertionError:
                status = "failed"
        tb = tb.tb_next

payload = json.dumps([status, line, reason, hits])
os.write(result_fd, (marker + payload).encode("ascii"))
os._exit({"passed": 0, "failed": 1, "probe_error": 2}[status])
"""

_ERRORS = frozenset(
    "AssertionError AttributeError ImportError ModuleNotFoundError SyntaxError NameError UnboundLocalError "
    "TypeError ValueError RuntimeError NotImplementedError KeyError IndexError OverflowError ArithmeticError "
    "ZeroDivisionError OSError FileNotFoundError PermissionError MemoryError RecursionError SystemExit "
    "KeyboardInterrupt StopIteration EOFError UnicodeError NoAssertion".split()
)


def _error(reason: str) -> dict:
    return {"status": "probe_error", "line": 0, "error": reason, "assertions": 0}


def _decode(process: subprocess.CompletedProcess, marker: str, lines: int) -> dict:
    if process.returncode in (124, 137):
        return _error("Timeout")
    if len(process.stdout) > 1024 or not process.stdout.startswith(marker.encode()):
        return _error("IncompleteExecution")
    try:
        status, line, reason, count = json.loads(process.stdout[len(marker) :])
        valid = (
            {"passed": 0, "failed": 1, "probe_error": 2}[status] == process.returncode
            and type(line) is int
            and 0 <= line <= lines
            and type(count) is int
            and 0 <= count <= 2**63
            and isinstance(reason, str)
            and (status != "passed" or (count and not line and not reason))
            and (status != "failed" or (line and reason == "AssertionError"))
        )
    except (ValueError, KeyError, TypeError, RecursionError):
        valid = False
    if not valid:
        return _error("InvalidResult")
    return {
        "status": status,
        "line": line,
        "error": reason if reason in _ERRORS or not reason else "OtherError",
        "assertions": count,
    }


def _execute(env: DockerEnvironment, script: str, packages: set[str]) -> dict:
    if not isinstance(env, DockerEnvironment) or not re.fullmatch(r"[0-9a-f]{12,64}", env.container_id or ""):
        raise ValueError("Expected a Docker task container")
    args = env.config.run_args
    if [a for a in args if a.startswith(("--network", "--net=")) or a == "--net"] != ["--network=none"]:
        raise ValueError("Expected --network=none")
    if env.config.forward_env or any(
        a.startswith(("-v", "--mount", "--volume", "--privileged", "--env", "-e")) for a in args
    ):
        raise ValueError("Unsafe task container")
    marker = uuid4().hex
    program = f"marker={marker!r}\nscript={script!r}\npackages={sorted(packages)!r}\n" + _RUNNER
    command = [
        "docker",
        "exec",
        "-i",
        "--user",
        "65534:65534",
        "-w",
        "/testbed",
        env.container_id,
        "/usr/bin/env",
        "-i",
        "PATH=/opt/miniconda3/envs/testbed/bin:/usr/local/bin:/usr/bin:/bin",
        "LANG=C.UTF-8",
        "OPENBLAS_NUM_THREADS=1",
        "OMP_NUM_THREADS=1",
        "/usr/bin/timeout",
        "-s",
        "KILL",
        "23",
        "/opt/miniconda3/envs/testbed/bin/python",
        "-I",
        "-B",
        "-",
    ]
    process = subprocess.run(
        command, input=program.encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=25
    )
    return _decode(process, marker, len(script.splitlines()))


def run_probe(env: DockerEnvironment, script: str, packages: set[str], out: Path) -> dict:
    """Record only bounded structured diagnostics. Never overwrite prior evidence."""
    if (out / "probe.json").exists() or (out / "probe.log").exists():
        raise FileExistsError("Refusing to replace probe evidence")
    try:
        validate(script, packages)
        result = _execute(env, script, packages)
    except ValueError:
        result = _error("ValidationError")
    except subprocess.TimeoutExpired:
        result = _error("Timeout")
    except OSError:
        result = _error("ExecutionError")
    with (out / "probe.json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
    with (out / "probe.log").open("x", encoding="utf-8") as stream:
        stream.write(" ".join(f"{key}={value}" for key, value in result.items())[:8190] + "\n")
    return result
