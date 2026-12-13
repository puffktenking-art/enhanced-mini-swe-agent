"""Keep optional probe outages separate from evidence for and against a revision."""

from collections.abc import Callable

_OBSERVED = ("passed", "failed")


def clean_controls(base: dict[str, str]) -> bool:
    """Only the original repository tests gate paired execution."""
    statuses = [status for name, status in base.items() if not name.startswith("public:")]
    return bool(statuses) and all(status == "passed" for status in statuses)


def optional_probe(call: Callable[[], str]) -> dict[str, str]:
    try:
        status = call()
    except Exception as exc:
        return {"status": "probe_error", "error": type(exc).__name__}
    if status not in _OBSERVED:
        return {"status": "probe_error", "error": "InvalidProbeStatus"}
    return {"status": status}


def failures(base: dict[str, str], draft: dict[str, str]) -> list[str]:
    return sorted(
        name
        for name, status in draft.items()
        if status == "failed"
        and (base.get(name) == "passed" or (name.startswith("public:") and base.get(name) == "failed"))
    )


def accept(base: dict[str, str], draft: dict[str, str], candidate: dict[str, str]) -> bool:
    def repository(results: dict[str, str]) -> set[str]:
        return {name for name in results if not name.startswith("public:")}

    tests = repository(base)
    if not tests or tests != repository(draft) or tests != repository(candidate) or not failures(base, draft):
        return False
    if any(results[name] not in _OBSERVED for results in (base, draft) for name in tests):
        return False
    required = {name for results in (base, draft) for name, status in results.items() if status in _OBSERVED}
    return all(candidate.get(name) == "passed" for name in required) and "failed" not in candidate.values()
