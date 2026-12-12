"""Evidence-based routing of visible failures; no model calls or repository ranking."""

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


@dataclass(frozen=True)
class FailureFrame:
    path: str
    line: int
    symbol: str = ""


@dataclass(frozen=True)
class FailureRoute:
    kind: str
    action: str
    reason: str
    frames: tuple[FailureFrame, ...] = ()
    error: str = ""

    @property
    def request_retrieval(self) -> bool:
        return self.action == "search"


def repository_path(value: str, execution_root: str = "/testbed") -> str | None:
    value = value.replace("\\", "/")
    prefix = execution_root.replace("\\", "/").rstrip("/") + "/"
    if value.casefold().startswith(prefix.casefold()):
        value = value[len(prefix):]
    elif value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        return None
    path = PurePosixPath(value)
    if ".." in path.parts or any(p in path.parts for p in ("site-packages", ".venv", "venv")):
        return None
    return path.as_posix() if value and path.suffix == ".py" else None


def _test_path(path: str) -> bool:
    p = PurePosixPath(path)
    return bool({"tests", "test"} & set(p.parts)) or bool(re.match(r"(?:test|repro|check)[_-].*\.py$", p.name))


def route_failure(command: str, output: str, *, known_paths: set[str],
                  execution_root: str = "/testbed") -> FailureRoute:
    frames = []
    pattern = r'(?:File [\"\']([^\"\']+\.py)[\"\'], line (\d+)(?:, in ([^\n]+))?|^\s*(?:E\s+)?([^\s:]+\.py):(\d+):(?: in ([^\n]+))?)'
    for match in re.finditer(pattern, output, re.MULTILINE):
        a, line, symbol, b, short_line, short_symbol = match.groups()
        path = repository_path(a or b, execution_root)
        if path:
            frame = FailureFrame(path, int(line or short_line), (symbol or short_symbol or "").strip())
            if not frames or frame != frames[-1]:
                frames.append(frame)
    errors = re.findall(r"^\s*(?:E\s+)?([\w.]+(?:Error|Exception)(?::[^\n]*)?)", output, re.MULTILINE)
    error = errors[-1] if errors else ""
    if "cannot import name" in error:
        for value in re.findall(r"\(([^()]+\.py)\)", error):
            path = repository_path(value, execution_root)
            if path:
                frames.append(FailureFrame(path, 1, "<import target>"))
    evidence = tuple(frames)
    if re.search(r"^(?:Error response from daemon: No such container|Cannot connect to the Docker daemon|"
                 r"docker:.*(?:daemon|connection refused))", output, re.IGNORECASE | re.MULTILINE):
        return FailureRoute("environment", "environment", "Docker execution infrastructure is unavailable.", evidence, error)
    if re.search(r"(?:SyntaxError|IndentationError|TabError):", error):
        if not frames:
            return FailureRoute("syntax_error", "diagnose", "Syntax failure has no safely mapped repository location.", evidence, error)
        test = _test_path(frames[-1].path)
        return FailureRoute("test_syntax" if test else "source_syntax", "repair_test" if test else "revise_patch",
                            "Repair the exact syntax location before assessing issue behavior; do not relocalize.", evidence, error)
    if re.search(r"(?:no tests ran|Ran 0 tests|collected 0 items|ERROR: (?:file or directory not found|not found:)|"
                 r"(?:python\S*|python\S*:).*can't open file|Unable to load file[^\n]*[\s\S]*No such file or directory)",
                 output, re.IGNORECASE):
        return FailureRoute("test_setup", "repair_test", "The verification command did not exercise the intended test.", evidence, error)
    if "ModuleNotFoundError" in error:
        return FailureRoute("import_unresolved", "diagnose", "Check import origin and baseline dependencies; a missing module alone is not an environment verdict.", evidence, error)
    production = [frame for frame in frames if not _test_path(frame.path)]
    if error and production:
        focus = production[-1]
        if focus.path in known_paths:
            return FailureRoute("known_location", "revise_patch", "The failure already has a candidate source location; inspect current code and revise the hypothesis.", evidence, error)
        return FailureRoute("new_location", "search", "A repository failure frame is outside the supplied candidates; request additional context, not a proven root cause.", evidence, error)
    if error.startswith("AssertionError"):
        return FailureRoute("behavior_failure", "diagnose", "An assertion failed without a production frame; inspect the assertion and repair hypothesis, without assuming a new location.", evidence, error)
    return FailureRoute("unknown", "diagnose", "Insufficient production-location evidence; let mini inspect the failure without forced search or stop.", evidence, error)


def failure_excerpt(route: FailureRoute, root: Path, *, radius: int = 12) -> str:
    """Read bounded current-source windows even when AST parsing would fail."""
    root = root.resolve()
    blocks = []
    seen = set()
    for frame in reversed(route.frames):
        if (frame.path, frame.line) in seen:
            continue
        seen.add((frame.path, frame.line))
        path = (root / frame.path).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        start, end = max(1, frame.line - radius), min(len(lines), frame.line + radius)
        if start > end:
            continue
        blocks.append(f"Current source {frame.path}:{start}-{end}\n" + "\n".join(
            f"{i}: {lines[i - 1]}" for i in range(start, end + 1)))
        if len(blocks) == 2:
            break
    return "\n\n".join(blocks)
