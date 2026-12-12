import pytest

from minisweagent.enhanced.repair.bundles import bundled_checks

EDITOR = "python - <<'PY'\nfrom pathlib import Path\np = Path('lib.py')\nassert p.exists()\np.write_text('change')\nPY"
ISSUE = "python - <<'PY'\nfrom lib import parse\nassert parse('a && b') == 2\nPY"
TEST = "python -m pytest -q tests/test_lib.py -k 'parse or nested'"


@pytest.mark.parametrize(
    ("command", "wanted"),
    [
        ("cd /testbed && " + EDITOR + "\n\n" + ISSUE + "\n" + TEST, (ISSUE, TEST)),
        (EDITOR + "\n" + TEST, (TEST,)),
        (ISSUE + "\n\ngit diff -- src/lib.py", (ISSUE,)),
        (ISSUE + "\nsed -n '1,90p' lib.py", (ISSUE,)),
        (ISSUE, ()),
        (EDITOR + "\ngit diff", ()),
        (EDITOR + "\n" + ISSUE + "\necho done", ()),
        (ISSUE + "\n" + TEST + " | tail", ()),
        (EDITOR + "\n" + ISSUE.replace("'PY'", "PY"), ()),
        ("cd subdir && " + ISSUE + "\ngit diff", ()),
        (ISSUE + "\n" + EDITOR, ()),
        (ISSUE + "\nPY\ngit diff", ()),
        ("echo test\n" + TEST, ()),
        (ISSUE + "\n" + TEST + " && true", ()),
        ("python - <<'PY'\nimport lib\nassert lib.x\nPY\nprintf '%s' x", ()),
        ("python - <<'PY'\nimport lib\nassert lib.x", ()),
        ("x" * 18000 + "\n" + TEST, ()),
    ],
)
def test_extract_only_complete_independent_checks(command, wanted):
    assert bundled_checks(command) == wanted
