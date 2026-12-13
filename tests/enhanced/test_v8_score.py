from pathlib import PureWindowsPath

import pytest

from experiments.v8.score import ROOT, experiment_dir, wsl_path


def test_scoring_root_preserves_spaces_and_case():
    assert wsl_path(PureWindowsPath(r"Z:\Team Data\scoring")) == "/mnt/z/Team Data/scoring"
    assert wsl_path(PureWindowsPath("d:/Workspace/scoring")) == "/mnt/d/Workspace/scoring"
    for path in ("relative/path", "E:relative", "//host/share/scoring"):
        with pytest.raises(ValueError, match="absolute Windows"):
            wsl_path(PureWindowsPath(path))


def test_experiment_directories_are_separate_and_restricted():
    for version in ("v8", "v81"):
        assert experiment_dir(version) == ROOT / "runs" / version
    for version in ("v9", "V81", "../v8", "v8/subdir", ""):
        with pytest.raises(ValueError, match="v8 or v81"):
            experiment_dir(version)
