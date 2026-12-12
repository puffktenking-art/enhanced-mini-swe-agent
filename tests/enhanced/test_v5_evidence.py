import json
import subprocess
import sys
from textwrap import dedent

import pytest

from minisweagent.enhanced.issue.parser import parse
from minisweagent.enhanced.testing.v5_probe import _RUN_PROBE, compare_example, plan_example, run_example
from minisweagent.enhanced.v5_issue import augment_issue

_PATCH = "+++ b/src/publicpkg/core.py\n"


def test_digest_preserves_exact_output_and_conditions_with_line_references():
    raw = dedent("""\
        Wrong output for a retained option

        Both the aliased and plain inputs should pass:
        Preserve the flag when the value is omitted.
        Expected output:
        ```text
        col | VALUE
            | case 2?
        ```

        <!--
        The bogus option should work only in comments.
        -->
        I'm not really sure if this should use a warning.
        """)
    result = augment_issue(raw)
    supplement = result.removeprefix(raw)
    assert result.startswith(raw)
    assert "L7–L8 (expected)" in supplement
    assert "> col | VALUE\n>     | case 2?" in supplement
    assert "L3 (condition)" in supplement
    assert "L4 (constraint)" in supplement
    assert "bogus" not in supplement
    assert "not really sure" not in supplement
    assert len(supplement.split()) <= 150
    assert augment_issue(result) == result


def _synthetic_result(example, replacement):
    variables = {
        "_v5_marker": "TEST-VERDICT:",
        "_v5_source": example.code.replace("from publicpkg import result", replacement),
        "_v5_expected_error": example.error,
        "_v5_expected_output": example.output,
        "_v5_assert_lines": example.assertion_lines,
    }
    header = "".join(f"{name} = {value!r}\n" for name, value in variables.items())
    result = subprocess.run([sys.executable, "-c", header + _RUN_PROBE], capture_output=True, check=True, text=True)
    return json.loads(result.stdout.removeprefix("TEST-VERDICT:"))


def test_reported_error_and_neighboring_type_check_classify_wrong_value():
    raw = dedent("""\
        ```python
        from publicpkg import result
        observed = result()
        ```

        The current output;
        ```text
        Traceback (most recent call last):
        TypeError: invalid value
        ```

        Expected behavior:
        The return value should be an int.
        """)
    example = plan_example(parse(raw), _PATCH)
    assert example is not None
    assert example.lines == (2, 13)
    assert example.error == "TypeError: invalid value"
    before = _synthetic_result(example, 'def result(): raise TypeError("invalid value")')
    assert before["status"] == "reported_error"
    wrong = _synthetic_result(example, "def result(): return 1.0")
    assert wrong["status"] == "assertion_failed"
    assert "Expected type 'int', observed float" in wrong["detail"]
    assert compare_example(example, before, wrong)["status"] == "still_failing"
    right = _synthetic_result(example, "def result(): return 1")
    assert compare_example(example, before, right)["status"] == "verified"


def test_interactive_output_and_timeout_guard():
    raw = dedent("""\
        ```pycon
        >>> from publicpkg import result
        >>> result()
        Traceback (most recent call last):
        ValueError: invalid
        ```

        Expected output:
        ```text
        'ready'
        ```
        """)
    example = plan_example(parse(raw), _PATCH)
    assert example is not None and example.output == "'ready'\n"
    before = _synthetic_result(example, 'def result(): raise ValueError("invalid")')
    wrong = _synthetic_result(example, "def result(): return 'Ready'")
    right = _synthetic_result(example, "def result(): return 'ready'")
    assert compare_example(example, before, wrong)["status"] == "still_failing"
    assert compare_example(example, before, right)["status"] == "verified"
    with pytest.raises(ValueError, match="offline Docker"):
        run_example(example, object(), sys.executable, 1)


def test_assertions_and_exception_only_have_different_evidence():
    raw = dedent("""\
        ```py
        from publicpkg import result
        assert result() == 'ready'
        print(result())
        ```
        """)
    example = plan_example(parse(raw), _PATCH)
    assert example is not None and example.assertion_lines == (2,)
    before = _synthetic_result(example, "def result(): return None")
    right = _synthetic_result(example, "def result(): return 'ready'")
    assert compare_example(example, before, right)["status"] == "verified"
    assert plan_example(parse(raw.replace("print(result())", "open('file')")), _PATCH) is None

    error_only = raw.replace("assert result() == 'ready'\n", "") + "\nValueError: invalid\n"
    example = plan_example(parse(error_only), _PATCH)
    assert example is not None and not example.assertion
    before = _synthetic_result(example, 'def result(): raise ValueError("invalid")')
    assert compare_example(example, before, {"status": "completed"})["status"] == "error_cleared"
