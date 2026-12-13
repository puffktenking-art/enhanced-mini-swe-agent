"""Select a verified revision using only paired visible evidence."""

_VISIBLE = ("passed", "failed", "skipped", "error")
_PROBE = ("passed", "failed", "probe_error")


def choose(
    *,
    base: dict[str, str],
    draft: dict[str, str],
    revision: dict[str, str],
    probes: list[dict],
) -> tuple[bool, str]:
    """Require a concrete repair and preserve every previously demonstrated pass.

    Source validity and a nonidentical patch are prerequisites checked by the caller.
    A probe error is neutral unless it leaves a previously protected pass unverified.
    """
    if base.keys() != draft.keys() or base.keys() != revision.keys():
        return False, "mismatched_targets"
    if any(status not in _VISIBLE for run in (base, draft, revision) for status in run.values()):
        return False, "invalid_visible_status"

    visible_fixed = False
    for name, before in base.items():
        first, after = draft[name], revision[name]
        if "passed" in (before, first) and after != "passed":
            return False, "visible_pass_lost"
        if (before, first, after) == ("passed", "failed", "passed"):
            visible_fixed = True

    issue_fixed = control_fixed = False
    for probe in probes:
        kind = probe.get("kind")
        states = tuple(probe.get(key) for key in ("base", "draft", "revision"))
        if kind not in ("issue", "control") or any(state not in _PROBE for state in states):
            return False, "invalid_probe"
        before, first, after = states
        if first == "passed" and after != "passed":
            return False, "draft_probe_lost"
        if kind == "control" and before == "passed" and after != "passed":
            return False, "control_lost"
        if kind == "issue" and states == ("failed", "failed", "passed"):
            issue_fixed = True
        if kind == "control" and states == ("passed", "failed", "passed"):
            control_fixed = True

    if visible_fixed:
        return True, "visible_regression_fixed"
    if issue_fixed:
        return True, "issue_fixed"
    if control_fixed:
        return True, "control_fixed"
    return False, "no_verified_gain"
