from pathlib import Path

import pytest
from b_httpbin import fingerprint


def test_httpbin_fixture_is_bound_to_wheels(tmp_path: Path):
    with pytest.raises(ValueError):
        fingerprint(tmp_path)
    wheel = tmp_path / "httpbin-0.10.2-py3-none-any.whl"
    wheel.write_bytes(b"test fixture")
    before = fingerprint(tmp_path)
    wheel.write_bytes(b"different build")
    assert fingerprint(tmp_path) != before
    changed = fingerprint(tmp_path)
    (tmp_path / "dependency.whl").write_bytes(b"a dependency")
    assert fingerprint(tmp_path) != changed
