"""Deliberately faulty offline controls. These never enter the paid experiment."""

import difflib
from pathlib import Path

from experiments.v7.gate import accept
from experiments.visible_pair import checked


def exercise(case: str, image: str, out: Path, run_pair, visible, sandbox) -> dict:
    sql = case.startswith("sqlfluff")
    path = "src/sqlfluff/rules/L031.py" if sql else "astroid/nodes/node_classes.py"
    with sandbox(case, image) as env:
        text = checked(env, f"cat {path}") + "\n"
    if sql:
        anchor = "            return (\n                self._lint_aliases_in_join("
        broken = "            if len(from_expression_elements) == 1:\n                return None\n\n" + anchor
        fixed = (
            """            if len(from_expression_elements) == 1:
                alias = from_expression_elements[0].get_child("alias_expression")
                if alias and alias.get_child("identifier"):
                    name = alias.get_child("identifier").raw
                    for ref in segment.get_child("select_clause").recursive_crawl("column_reference"):
                        if ref.get_child("dot") and ref.raw.startswith(name + "."):
                            return None

"""
            + anchor
        )
    else:
        anchor = "                    return value.getitem(index, context)"
        broken = "                    continue"
        fixed = """                    inferred = next(value.infer(context), None)
                    if isinstance(inferred, Dict):
                        return inferred.getitem(index, context)
                    continue
                except InferenceError:
                    continue"""

    def diff(replacement: str) -> bytes:
        assert text.count(anchor) == 1
        edited = text.replace(anchor, replacement)
        return "".join(
            difflib.unified_diff(text.splitlines(True), edited.splitlines(True), "a/" + path, "b/" + path)
        ).encode()

    def replay(patch: bytes, note: str) -> bytes:
        if not patch:
            return diff(broken)
        assert "failed" in note and "::" in note
        return diff(fixed)

    result = run_pair(case, image, out, replay, probe=False)
    assert result["status"] == "accepted_revision" and result["draft_sha256"] != result["selected_sha256"]
    baseline = visible(case, image, out, "public-base")
    correction = visible(case, image, out, "public-fixed", diff(fixed))
    regression = visible(case, image, out, "public-broken", diff(broken))
    assert baseline["public:example"] == "failed" and correction["public:example"] == "passed"
    assert accept(baseline, regression, correction) and not accept(baseline, baseline, regression)
    return result | {"negative_control_rejected": True, "public_reproduced": True}
