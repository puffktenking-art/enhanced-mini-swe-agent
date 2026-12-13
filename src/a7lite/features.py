"""Named arms plus composable switches. V0 is the original code path."""
GROUPS = {
    "a": ("parse", "tests", "probe", "coverage"),
    "b42": ("rank", "focus", "links", "trace", "followup"),
    "c": ("validate", "recover", "diagnose"),
    "b46": ("evidence", "frontier", "review"),
}
ARMS = {
    "v0": (), "plain": (), "b": ("b42",), "bc": ("b42", "c"), "abc": ("b42", "c", "a"),
    "full": tuple(GROUPS), "hybrid": ("b42", "hybrid"),
    "hybrid-v2": ("b42", "hybrid-v2"),
}


def resolve(variant, profile, enable="", disable=""):
    def expand(names):
        names = set(filter(None, (n.strip().lower() for n in names)))
        valid = set(GROUPS).union(*GROUPS.values(), {"hybrid", "hybrid-v2"})
        if names - valid:
            raise ValueError("Unknown module: " + ", ".join(sorted(names - valid)))
        return {s for n in names for s in GROUPS.get(n, (n,))}

    on = expand(ARMS[variant]) | expand(enable.split(","))
    off = expand(disable.split(","))
    on -= off
    if profile == "basic":
        on -= expand(["a", "b42"])
    if profile != "full":
        on -= expand(["b46", "coverage"])
    if profile in {"search", "basic"}:
        on -= expand(["probe", "diagnose", "followup"])
    if "rank" not in on:
        if profile != "basic" and (on & expand(["b42", "hybrid", "hybrid-v2"])) and "rank" not in off:
            raise ValueError("Enable rank or b42 for the B navigation submodules")
        on -= expand(["b42", "hybrid", "hybrid-v2"])
    if {"hybrid", "hybrid-v2"} <= on:
        raise ValueError("Select one of hybrid and hybrid-v2")
    return frozenset(on)
