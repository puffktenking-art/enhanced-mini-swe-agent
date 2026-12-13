"""No task data or network calls. Use visibly different original and replacement code."""

import pytest

from experiments.v10.score import digest
from experiments.v11.checks import SCHEMA, accepted_scripts, freeze_checks, prompt, sources
from experiments.v11.model import review_request
from minisweagent.enhanced.v11.review import opportunities, task

PATCH = """diff --git a/src/sample/core.py b/src/sample/core.py
index 1234..5678 100644
--- a/src/sample/core.py
+++ b/src/sample/core.py
@@ -10,1 +10,1 @@ def total():
-    return 0
+    return 12345
@@ -21 +21 @@
-flag = False
+flag = True
"""


def test_contract_writer_gets_only_original_context():
    paths = sources(PATCH)
    assert paths == {"src/sample/core.py": [10, 21]}
    request = review_request(prompt("Example bug", "def total(): return 0", {"sample"}), SCHEMA)
    text = request["messages"][0]["content"]
    assert "12345" not in text and "Example bug" in text and "def total(): return 0" in text
    assert request["response_format"]["json_schema"]["schema"] == SCHEMA
    assert set(SCHEMA["required"]) == {"contract", "example", "variant", "control", "neighbor"}


@pytest.mark.parametrize("bad", ["../bad.py", "pkg/tests/test_core.py", "src/demo/bin.sh", ".config", "other path"])
def test_invalid_location_cannot_influence_retrieval(bad):
    with pytest.raises(ValueError):
        sources(PATCH.replace("src/sample/core.py", bad))


def test_checks_are_frozen_verbatim_and_invalid_slots_do_not_mask_valid_ones(tmp_path):
    plan = {
        "example": "import sample\nassert sample.total() == 1",
        "variant": "import os\nassert os.getcwd()",
        "neighbor": "import sample",
        "control": "import sample\nassert sample.flag",
        "untrusted": "assert False",
    }
    selected = accepted_scripts(plan, {"sample"})
    assert selected == {key: plan[key] for key in ["example", "control"]}
    seal = freeze_checks(tmp_path, selected)
    assert digest((tmp_path / "checks.json").read_bytes()) == seal
    with pytest.raises(FileExistsError):
        freeze_checks(tmp_path, {})


def test_verified_failures_are_the_only_trigger():
    names = ["lost", "same", "flaky", "skipped"]
    base = dict.fromkeys(names, "passed")
    draft = dict(zip(names, ("failed", "passed", "error", "skipped"), strict=True))
    probes = [
        dict(name="bad", kind="issue", base="probe_error", draft="failed"),
        dict(name="variant", kind="issue", base="failed", draft="failed"),
        dict(name="control", kind="control", base="passed", draft="failed"),
        dict(name="unused", kind="issue", base="passed", draft="passed"),
    ]
    lost, broken = opportunities(base, draft, probes)
    assert lost == ["lost"] and broken == ["variant", "control"]
    assert opportunities({}, {}, probes[:1]) == ([], [])
    assert opportunities(base, draft, probes[:1]) == (["lost"], [])
    text = task("issue", PATCH, lost, broken, dict(variant="S1", control="S2", unused="S3"))
    assert "S1" in text and "S2" in text and "S3" not in text
    with pytest.raises(ValueError):
        opportunities(base, {}, [])
