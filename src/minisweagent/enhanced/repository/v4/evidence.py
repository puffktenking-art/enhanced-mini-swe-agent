"""Extract only source locations that can be grounded in this checkout."""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from ..retrieval import RepositoryIndex, Snippet

PATH = re.compile(r"(?<![\w./\\-])((?:[A-Za-z]:)?[\w./\\-]+\.py)\b")
LINE = re.compile(r"""(?:["']?,\s*line\s+|:| +at line +)(\d+)\b""")
IDENTIFIER = re.compile(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
GENERIC = frozenset(
    "error test assert output input main build run open read write setup check get set add remove update print "
    "result value data object class function method self cls model args case file path type return list str dict "
    "load save format line start end log unknown exception message code name call default key old new search "
    "fix command python issue debug report example module string item version time items text parse".split()
)


def production(path: str) -> bool:
    p = PurePosixPath(path)
    return not (
        {"tests", "test", "testing", "site-packages", ".venv", "venv", "examples", "docs"} & set(p.parts)
        or p.stem.startswith(("test_", "repro_", "conftest"))
        or p.stem.endswith("_test")
    )


def distinctive(word: str) -> bool:
    return len(word.strip("_")) >= 3 and word.strip("_").lower() not in GENERIC


@dataclass(frozen=True, order=True)
class Anchor:
    path: str
    line: int = 0
    symbol: str = ""


class SourceMap:
    """Index identifiers and unambiguous path suffixes once per repository revision."""

    def __init__(self, index: RepositoryIndex):
        self.revision = index.revision
        self.by_path: dict[str, list[Snippet]] = {}
        self.symbols: dict[str, set[Anchor]] = {}
        self.paths: dict[str, set[str]] = {}
        for item in index.snippets:
            if not production(item.path):
                continue
            if item.path not in self.by_path:
                parts = item.path.split("/")
                for i in range(len(parts)):
                    self.paths.setdefault("/".join(parts[i:]), set()).add(item.path)
            self.by_path.setdefault(item.path, []).append(item)
            if item.symbol != "<module>":
                for name in {item.symbol, item.symbol.split(".")[-1]}:
                    self.symbols.setdefault(name, set()).add(Anchor(item.path, item.start_line, item.symbol))

    def resolve(self, raw: str, *, from_issue: bool) -> str | None:
        value = raw.replace("\\", "/")
        if ".." in value.split("/") or "//" in value:
            return None
        path = value.removeprefix("/testbed/").removeprefix("./")
        if path in self.by_path:
            return path
        if not from_issue and (path.startswith("/") or ":" in path or "site-packages/" in path):
            return None
        if "/" not in path and path in {"__init__.py", "setup.py", "main.py", "conftest.py"}:
            return None
        if path in self.paths and len(self.paths[path]) == 1:
            return next(iter(self.paths[path]))
        if from_issue:
            parts = path.split("/")
            for j in range(1, len(parts) - 1):
                suffix = "/".join(parts[j:])
                if suffix in self.by_path:
                    return suffix
        return None

    def extract(self, text: str, *, from_issue: bool = False) -> set[Anchor]:
        """Parse explicit references, never execute tool output or open a reported path."""
        bounded = text[:16000] + "\n" + text[-16000:] if len(text) > 32000 else text
        anchors = set()
        for match in PATH.finditer(bounded):
            path = self.resolve(match[1], from_issue=from_issue)
            if not path:
                continue
            line_match = LINE.match(bounded, match.end())
            number = int(line_match[1]) if line_match and len(line_match[1]) < 9 else 0
            anchors.add(Anchor(path, number))
        for match in IDENTIFIER.finditer(bounded):
            word = match[0]
            pieces = word.split(".")
            if pieces[-1] == "py":
                continue
            name = ".".join(pieces[-2:])
            qualified = len(pieces) > 1 and name in self.symbols
            name = name if qualified else pieces[-1]
            if name not in self.symbols or (not qualified and not distinctive(name)):
                continue
            explicit = (
                len(pieces) > 1
                or bounded[match.end() : match.end() + 1] in ("(", chr(96))
                or bounded[max(0, match.start() - 6) : match.start()].endswith(("def ", "class "))
                or "_" in name.strip("_")
                or bool(re.search("[a-z][A-Z]", name))
            )
            choices = self.symbols[name]
            if explicit and (len(choices) == 1 or qualified and len(choices) <= 2):
                anchors.update(choices)
        return anchors
