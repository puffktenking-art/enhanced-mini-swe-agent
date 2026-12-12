"""Filter noisy command output before extracting locations for an optional follow-up."""

import re

SEARCH = re.compile(r"(?:^|[;&|]\s*)(?:git\s+grep|(?:e?grep|rg))\s")
MATCH = re.compile(r"^((?:/testbed/|\./)?[-\w./]+\.py:\d{1,7}):")
FRAME = re.compile(r'^\s*(?:File ["\x27]([^"\x27]+\.py)["\x27], line (\d{1,7})|([\w./-]+\.py):(\d{1,7}):)')
EXCEPTION = re.compile(r"^\s*(?:E\s+)?(?:[\w.]+(?:Error|Exception)|Exception)(?::|$)", re.MULTILINE)


def grounded_lines(command: str, output: str, *, confidence: str) -> str:
    """Keep stack locations and small targeted searches. Ignore warnings, diffs and source listings."""
    if not output or len(output) > 64000:
        return ""
    if EXCEPTION.search(output):
        frames = []
        for line in output.splitlines():
            match = FRAME.match(line)
            if match and not re.search(r"\b\w*Warning:", line):
                a, first, b, second = match.groups()
                frames.append(f"{a or b}:{first or second}")
        if frames:
            return "\n".join(dict.fromkeys(frames[-8:]))
    if confidence == "high" or not SEARCH.search(command.strip()) or "\n" in command:
        return ""
    matches = [m[1] for line in output.splitlines() if (m := MATCH.match(line))]
    return "\n".join(matches) if 0 < len(matches) <= 4 else ""
