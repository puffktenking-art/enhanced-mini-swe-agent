"""Recover a duplicated boundary line only when it uniquely fixes a syntax error."""

from experiments.v7.dev import digest, load
from experiments.v8.flow import OUT, candidate, folder, history, parallel, probes, verify_image
from experiments.v8.focus import difference, edit_lines, render
from experiments.visible_pair import save


def align(text, allowed, edits):
    try:
        edit_lines(text, allowed, edits)
    except SyntaxError:
        pass
    else:
        raise ValueError("Original edit already valid")
    raw = text.splitlines()
    choices = []
    for i, edit in enumerate(edits):
        end = edit["end"]
        lines = edit["code"].splitlines()
        if not (lines and 0 < end < len(raw) and lines[-1].strip() and lines[-1] == raw[end]):
            continue
        amended = edits[:i] + [edit | {"end": end + 1}] + edits[i + 1 :]
        try:
            final = edit_lines(text, allowed, amended)
        except (SyntaxError, ValueError):
            continue
        choices.append((final, amended))
    if len(choices) != 1:
        raise ValueError("Need a unique, compilable exact boundary")
    return choices[0]


def main():
    history()
    checks, _ = probes()
    work = load(OUT / "focus-02.json")
    prior = folder("iter-02")
    overrides = load(OUT / "compatibility-01.json")
    cases = [
        case for case in work if (prior / case / "error.json").exists() and (prior / case / "response.json").exists()
    ]

    def revise(case, out):
        spec = work[case]
        src = folder(spec["evidence"]) / case
        info = load(src / "result.json")
        path = spec["file"]
        original = load(src / "source.json")[path]
        if digest(original.encode()) != info["sources"][path] or info["image"] != verify_image(case):
            raise ValueError("Mismatched source")
        if info["check"] != digest(checks[case].encode()):
            raise ValueError("Mismatched controls")
        response = prior / case / "response.json"
        result, amended = align(original, render(original, spec["intervals"])[1], load(response)["edits"])
        extra = overrides.get(case)
        if extra:
            old, new = extra["old"], extra["new"]
            if old in original or result.count(old) != extra["count"]:
                raise ValueError("The reviewed API change does not match this candidate")
            result = result.replace(old, new)
            compile(result, path, "exec")
        save(
            out,
            "provenance.json",
            {
                "source": "iter-02",
                "response_sha256": digest(response.read_bytes()),
                "method": "Exact right boundary alignment. Apply separately reviewed API compatibility change if recorded.",
                "adjusted": amended,
                "offline_api_fix": extra,
            },
        )
        return candidate(case, info, difference(path, original, result), checks[case], out)

    parallel(cases, folder("realign-a"), revise, 2)


if __name__ == "__main__":
    main()
