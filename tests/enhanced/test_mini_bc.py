from pathlib import Path

import pytest

from minisweagent.enhanced.adapters import Budget
from minisweagent.enhanced.contracts import RepoContext, Snippet, TestResult
from minisweagent.enhanced.events import EventLog
from minisweagent.enhanced.mini_bc import BCStages, prepare_b42, render_hints
from minisweagent.enhanced.patch.generator import PatchService
from minisweagent.enhanced.patch.validator import git
from minisweagent.enhanced.repository.v3 import VARIANTS
from minisweagent.enhanced.repository.v4.navigation import LIGHT
from minisweagent.enhanced.versioning.manager import VersionManager
from minisweagent.models.test_models import DeterministicModel


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q")
    (path / "types.py").write_bytes(b"class Parser:\n    def normalize(self, value):\n        return value.strip()\n")
    git(path, "add", "types.py")
    git(path, "-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-qm", "initial")
    return path


@pytest.mark.parametrize("variant", list(VARIANTS))
def test_rank_order_survives_c_handoff(source: Path, variant: str) -> None:
    rev = git(source, "rev-parse", "HEAD").decode().strip()
    record = prepare_b42(source, rev, "Parser.normalize fails on None", variant)
    wire = RepoContext.from_dict(record["context"])
    ranked = record["c_context"]["ranked_candidates"]
    assert wire.revision == rev == record["c_context"]["revision"]
    assert any(s.symbol == "Parser.normalize" for s in wire.snippets)
    assert [(s.path, s.symbol, s.start_line) for s in wire.snippets] == [
        (r["path"], r["symbol"], r["start_line"]) for r in ranked
    ]
    assert variant in record["c_context"]["instructions"]


def test_no_stale_lines_in_diagnosis(source: Path, tmp_path: Path) -> None:
    manager = VersionManager(str(source), events=EventLog(tmp_path / "trace"), parent=str(tmp_path))
    rev = manager.base_revision
    base = RepoContext(rev, [Snippet("types.py", "Parser.normalize", 2, 3, "return value.strip()")])
    stages = BCStages(PatchService(manager, DeterministicModel(outputs=[])), Budget(2), base)
    log = '  File "/testbed/types.py", line 3, in normalize\nAttributeError: missing strip'
    before = stages.diagnose(TestResult(rev, stdout=log, returncode=1), RepoContext(rev, []), "", [])
    after = stages.diagnose(TestResult("next", stdout=log, returncode=1), RepoContext("next", []), "", [])
    assert "Parser.normalize" in before.hypothesis
    assert "Parser.normalize" not in after.hypothesis


def test_rejects_mismatched_or_dirty_input(source: Path) -> None:
    with pytest.raises(ValueError, match="clean checkout"):
        prepare_b42(source, "wrong", "normalize", "V1")
    rev = git(source, "rev-parse", "HEAD").decode().strip()
    (source / "types.py").write_bytes(b"")
    with pytest.raises(ValueError, match="clean checkout"):
        prepare_b42(source, rev, "normalize", "V3-C")


def test_light_retains_v1_and_only_previews_first_three(source: Path) -> None:
    (source / "more.py").write_text(
        "".join(f"def normalize_{i}():\n    return 'preview {i}'\n" for i in range(10)), encoding="utf-8"
    )
    git(source, "add", "more.py")
    git(source, "-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-qm", "more")
    rev = git(source, "rev-parse", "HEAD").decode().strip()
    full = prepare_b42(source, rev, "normalize", "V1")
    light = prepare_b42(source, rev, "normalize", LIGHT)
    assert light["context"] == full["context"]
    assert len(light["context"]["hits"]) == 8
    text = render_hints(light)
    for rank, hit in enumerate(light["context"]["hits"], 1):
        assert f"#{rank} {hit['path']}:{hit['start_line']}-{hit['end_line']} {hit['symbol']}" in text
        assert (f"#{rank} L" in text) == (rank <= 3)
    assert "Source blocks" not in text and "Source blocks" in render_hints(full)
