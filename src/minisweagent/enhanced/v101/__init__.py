"""One final admission rule for both explicit submissions and recovered edits."""

from minisweagent import Environment
from minisweagent.enhanced.v101.submission import source_only


def admit(env: Environment, patch: str, *, origin: str, expected_head: str) -> tuple[str, str]:
    """Allow dropping verified test edits only on an explicit submission."""
    if origin == "empty" and not patch:
        return "empty", ""
    if origin not in {"explicit", "checkpoint"} or not patch:
        raise ValueError("Inconsistent submission origin")
    mode, clean = source_only(env, patch, expected_head=expected_head)
    if mode == "unchanged" and clean == patch:
        return mode, clean
    if mode == "source_only" and origin == "explicit" and clean and clean != patch:
        return mode, clean
    return "rejected", ""
