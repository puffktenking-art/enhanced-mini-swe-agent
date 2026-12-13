"""Bound repeated repository observations while preserving the original tool protocol."""

from collections.abc import Sequence

TOOL_CHARS = 12_000
_MARK = "\n[output shortened, inspect a narrower range if needed]\n"


def _clip(text: str, size: int) -> str:
    if len(text) <= size:
        return text
    if size <= len(_MARK):
        return _MARK[:size]
    head = (size - len(_MARK)) // 2
    tail = size - head - len(_MARK)
    return text[:head] + _MARK + text[-tail:]


def view(messages: Sequence[dict], *, limit: int = TOOL_CHARS) -> list[dict]:
    """Keep the issue and action IDs intact. Newer observations get the spare space."""
    if limit < 0:
        raise ValueError("Expected a nonnegative context allowance")
    result = list(messages)
    indices = [i for i, m in enumerate(messages) if m["role"] == "tool" and isinstance(m.get("content"), str)]
    if not indices:
        return result
    minimum = min(480, limit // len(indices))
    sizes = {i: min(minimum, len(messages[i]["content"])) for i in indices}
    spare = limit - sum(sizes.values())
    # Share the most recent command group before allocating more room to older output.
    last = max((i for i, m in enumerate(messages) if m["role"] == "assistant"), default=-1)
    current = [i for i in indices if i > last]
    older = [i for i in indices if i < last]
    for left, i in enumerate(sorted(current, key=lambda k: len(messages[k]["content"])), 1):
        extra = min(spare // (len(current) + 1 - left), len(messages[i]["content"]) - sizes[i])
        sizes[i] += extra
        spare -= extra
    for i in reversed(older):
        extra = min(spare, len(messages[i]["content"]) - sizes[i])
        sizes[i] += extra
        spare -= extra
    for i, size in sizes.items():
        msg = messages[i]
        if len(msg["content"]) > size:
            result[i] = msg | {"content": _clip(msg["content"], size)}
    return result
