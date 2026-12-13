"""Public Astroid examples, including equivalent triggers for the reported stack frames."""

CHECKS: dict[str, tuple[str, str]] = {
    "pylint-dev__astroid-1268": (
        "tests/unittest_nodes.py -k 'as_string or test_unknown'",
        """
from astroid import nodes

assert isinstance(nodes.Unknown().as_string(), str)
""",
    ),
    "pylint-dev__astroid-1866": (
        "tests/unittest_brain_builtin.py -k string_format",
        """
from astroid import extract_node

# The issue supplies the failing inference frame but no standalone input.
for template in ("'{:d}'.format(None)", "'{x:.2f}'.format(x=None)"):
    try:
        list(extract_node(template).infer())
    except TypeError as error:
        if "NoneType.__format__" not in str(error):
            raise
        raise AssertionError("Formatting None during inference must not crash") from error
assert next(extract_node("'{:02d}'.format(3)").infer()).value == "03"
""",
    ),
    "pylint-dev__astroid-1978": (
        "tests/unittest_raw_building.py",
        """
from pathlib import Path
import sys
import tempfile
import warnings
from astroid.builder import AstroidBuilder

# Exercise the reported imported-member lookup with a real module-level deprecated alias.
root = Path(tempfile.mkdtemp())
(root / "deprecated_types.py").write_text('''
import warnings
class Long:
    pass
def __getattr__(name):
    if name == "long":
        warnings.warn("future long alias", FutureWarning)
    raise AttributeError(name)
''')
(root / "public_types.py").write_text("from deprecated_types import Long as long")
sys.path.insert(0, str(root))
import public_types
with warnings.catch_warnings(record=True) as records:
    warnings.simplefilter("always", FutureWarning)
    result = AstroidBuilder().inspect_build(public_types)
assert "long" in result.locals
leaked = [str(w.message) for w in records if w.category == FutureWarning]
assert not leaked, leaked
""",
    ),
    "pylint-dev__astroid-1333": (
        "tests/unittest_modutils.py tests/unittest_manager.py -k 'namespace or modpath_from_file or get_module_files'",
        """
from pathlib import Path
import subprocess
import sys
import tempfile
import pylint

# Missing pylint makes this probe inconclusive. Astroid alone cannot establish the CLI behavior.
root = Path(tempfile.mkdtemp())
(root / "src/project").mkdir(parents=True)
(root / "src/__init__.py").touch()
(root / "src/project/file.py").touch()
result = subprocess.run(
    [sys.executable, "-m", "pylint", "src/project"], cwd=root, text=True,
    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10,
)
if "F0010" in result.stdout and "__init__.py" in result.stdout:
    raise AssertionError(result.stdout)
if result.returncode != 0:
    raise RuntimeError(result.stdout)
""",
    ),
}
