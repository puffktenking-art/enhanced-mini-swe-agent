"""Extra developer checks for Astroid's rendering, inference and inspection boundaries."""

CHECKS: dict[str, str] = {
    "pylint-dev__astroid-1268": """
from astroid import extract_node, nodes, util

placeholder = nodes.Unknown()
expected = str(placeholder)
assert expected.endswith("()") and "." in expected, expected
collection = extract_node("[0, 'keep']")
try:
    rendered = placeholder.as_string()
    collection.elts[0] = placeholder
    placeholder.parent = collection
    embedded = collection.as_string()
except AttributeError as exc:
    raise AssertionError("Unknown must support normal visitor dispatch") from exc
assert rendered == expected, (rendered, expected)
assert embedded == f"[{expected}, 'keep']", embedded
assert next(placeholder.infer()) is util.Uninferable
""",
    "pylint-dev__astroid-1866": """
from astroid import extract_node, nodes, util

def infer(source):
    try:
        return list(extract_node(source).infer())
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise AssertionError(f"Formatting error escaped inference for {source}: {exc}") from exc

for source in (
    "'{:.3f}'.format('text')",
    "'{count:d}'.format(count='many')",
    "'{0:broken}'.format(7)",
    "'{missing}'.format(actual=3)",
    "'{1}'.format(9)",
    "'{value:.1f}'.format(value=None)",
):
    results = infer(source)
    assert len(results) == 1 and results[0] is util.Uninferable, (source, results)

for source, expected in (
    ("'{}'.format(None)", "None"),
    ("'{n!r} / {v:03d}'.format(n=None, v=7)", "None / 007"),
    ("'{0:.1f}'.format(4.5)", "4.5"),
):
    results = infer(source)
    assert len(results) == 1 and isinstance(results[0], nodes.Const), (source, results)
    assert results[0].value == expected, (source, results[0].value)
""",
    "pylint-dev__astroid-1978": """
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import logging
from pathlib import Path
import sys
import tempfile
import warnings
from astroid import nodes
from astroid.builder import AstroidBuilder

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    (root / "legacy_types.py").write_text('''
import sys
import warnings
class Number:
    pass
def __getattr__(name):
    if name in ("available", "retired"):
        print("out-" + name)
        print("err-" + name, file=sys.stderr)
        warnings.warn("deprecated " + name, FutureWarning)
        if name == "available":
            return Number
    raise AttributeError(name)
''')
    (root / "published_types.py").write_text('''
import sys
import warnings
from legacy_types import Number as available, Number as retired
def __dir__():
    return ["available", "retired", "dynamic"]
def __getattr__(name):
    if name == "dynamic":
        print("out-" + name)
        print("err-" + name, file=sys.stderr)
        warnings.warn("deprecated " + name, FutureWarning)
        return 42
    raise AttributeError(name)
''')
    sys.path.insert(0, directory)
    import published_types

    log = StringIO()
    handler = logging.StreamHandler(log)
    logger = logging.getLogger()
    old_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    out, err = StringIO(), StringIO()
    try:
        with warnings.catch_warnings(record=True) as received:
            warnings.simplefilter("always", FutureWarning)
            with redirect_stdout(out), redirect_stderr(err):
                built = AstroidBuilder().inspect_build(published_types)
            warnings.warn("outside inspection", FutureWarning)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
        sys.path.pop(0)
    assert isinstance(built.locals["available"][0], nodes.ImportFrom)
    assert isinstance(built.locals["retired"][0], nodes.EmptyNode)
    assert built.locals["dynamic"][0].value == 42
    messages = [str(w.message) for w in received if w.category is FutureWarning]
    assert messages == ["outside inspection"], messages
    captured = log.getvalue()
    for name in ("available", "retired", "dynamic"):
        for stream in ("out", "err"):
            marker = stream + "-" + name
            assert marker in captured, (marker, captured)
            assert marker not in out.getvalue() + err.getvalue(), marker
""",
}

REVIEWS: dict[str, str] = {
    "pylint-dev__astroid-1268": (
        "The first visitor returned only the node name. A bare identifier denotes a variable, "
        "whereas an Unknown placeholder already has a stable constructor representation. "
        "Compare the existing NodeNG string conversion at @astroid/nodes/node_ng.py:179 with "
        "the rendering of inference objects around @astroid/nodes/as_string.py:637. "
        "Implement the missing visitor by reusing the node's own string conversion. "
        "Check that it still works as a list element, without changing inference, name or qname."
    ),
    "pylint-dev__astroid-1866": (
        "Rejecting all None arguments loses valid formatting such as '{}'.format(None). "
        "A nonempty string passed to a numeric format specification raises ValueError instead. "
        "At @astroid/brain/brain_builtin_inference.py:956 the actual formatting call is the point "
        "where compatibility becomes known. Keep the existing Const checks, remove blanket None "
        "rejections and extend the narrowly scoped formatting exception handler to cover both "
        "TypeError and ValueError alongside missing arguments. Return the existing Uninferable "
        "sentinel on failure. Preserve successful conversions and positional and keyword formatting."
    ),
    "pylint-dev__astroid-1978": (
        "A warning filter alone leaves writes to stdout and stderr visible to the caller. "
        "See @astroid/modutils.py:183 for the repository convention of redirecting streams, "
        "then logging nonempty stderr at ERROR and stdout at INFO. Apply that convention to "
        "dynamic lookups in @astroid/raw_building.py:394 and @astroid/raw_building.py:474. "
        "Consider a shared, narrowly scoped helper. Preserve warning isolation and guarantee "
        "the streams are restored before emitting logs, including when lookup raises AttributeError. "
        "Both a resolved alias and a missing alias should retain their diagnostics, with the original "
        "import-node versus dummy-node behavior intact. Do not globally silence output or warnings."
    ),
}
