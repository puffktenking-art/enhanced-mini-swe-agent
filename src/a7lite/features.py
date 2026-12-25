"""Named arms plus composable switches. V0 is the original code path."""
GROUPS = {
    "a": ("parse", "tests", "probe", "coverage"),
    "b42": ("rank", "focus", "links", "trace", "followup"),
    "c": ("validate", "recover", "diagnose"),
    "b46": ("evidence", "frontier", "review"),
}
LITE46 = ("qualify", "diff_verify", "evidence_lite", "auto_submit")
EXPERIMENTS = ("manual", "behavior", "reconcile", "refocus", "p21", "a_lite", "lean", "balance", "control_select", "algo", "l1", "adaptive_verify")
ALIASES = {"lite46": LITE46}
ARMS = {
    "v0": (), "plain": (), "b": ("b42",), "bc": ("b42", "c"), "abc": ("b42", "c", "a"),
    "full": tuple(GROUPS), "hybrid": ("b42", "hybrid"),
    "hybrid-v2": ("b42", "hybrid-v2"),
    "v2-qual": ("b42", "hybrid-v2", "qualify"),
    "v2-diff": ("b42", "hybrid-v2", "qualify", "diff_verify", "evidence_lite"),
    "v2-lite46": ("b42", "hybrid-v2", "lite46"),
}


def resolve(variant, profile, enable="", disable=""):
    def expand(names):
        names = set(filter(None, (n.strip().lower() for n in names)))
        valid = set(GROUPS).union(*GROUPS.values(), set(ALIASES), *ALIASES.values(), EXPERIMENTS, {"hybrid", "hybrid-v2"})
        if names - valid:
            raise ValueError("Unknown module: " + ", ".join(sorted(names - valid)))
        return {s for n in names for s in GROUPS.get(n, ALIASES.get(n, (n,)))}

    on = expand(ARMS[variant]) | expand(enable.split(","))
    off = expand(disable.split(","))
    on -= off
    if profile == "basic":
        on -= expand(["a", "b42"])
    if profile != "full":
        on -= expand(["b46", "lite46", "coverage"])
    if profile in {"search", "basic"}:
        on -= expand(["probe", "diagnose", "followup"])
    if "rank" not in on:
        if profile != "basic" and (on & expand(["b42", "hybrid", "hybrid-v2"])) and "rank" not in off:
            raise ValueError("Enable rank or b42 for the B navigation submodules")
        on -= expand(["b42", "hybrid", "hybrid-v2"])
    if {"hybrid", "hybrid-v2"} <= on:
        raise ValueError("Select one of hybrid and hybrid-v2")
    if on.intersection(EXPERIMENTS):
        if not {"qualify", "diff_verify", "evidence_lite"} <= on or "auto_submit" in on or "review" in on:
            raise ValueError("Use the full v2-diff profile without automatic submission or review gates")
        if "refocus" in on and "followup" not in on:
            raise ValueError("refocus requires followup")
        if "p21" in on and ("behavior" not in on or on.intersection({"reconcile", "refocus"})):
            raise ValueError("Use P2.1 with behavior and without P3/P4")
        if "balance" in on and "lean" not in on:
            raise ValueError("balance requires lean")
        if "control_select" in on and "balance" not in on:
            raise ValueError("control_select requires balance")
        if "l1" in on and "algo" not in on:
            raise ValueError("l1 requires algo")
        if "adaptive_verify" in on and "l1" not in on:
            raise ValueError("adaptive_verify requires Algo+L1")
        if on.intersection({"a_lite", "lean", "algo", "l1"}) and (on - {"manual", "lean", "balance", "control_select", "algo", "l1", "adaptive_verify"}) != (
            expand(ARMS["v2-diff"]) | {"behavior", "p21", "a_lite"}
        ):
            raise ValueError("Use P2.2-A as the base for a_lite, lean, or algo")
        on.add("manual")
    return frozenset(on)
