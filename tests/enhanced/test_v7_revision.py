import pytest

from experiments.v7.revision import build_patch, prompt_source


def test_base_anchored_edits_enforce_identity_and_order():
    source = {"src/a.py": "one\ntwo\nthree\n"}
    edits = [{"path": "src/a.py", "old": name, "new": name.upper()} for name in ("three", "one")]
    patch = build_patch(source, edits)
    assert patch == build_patch(source, edits[::-1])
    assert b"-one\n+ONE\n two\n-three\n+THREE\n" in patch
    for wrong in ({"path": "test/x.py"}, {"old": "missing"}, {"old": "e"}, {"old": "one\ntwo"}):
        with pytest.raises(ValueError):
            build_patch(source, edits + [edits[0] | wrong])


def test_source_window_follows_correct_file():
    source = "".join(f"target line {i}\n" for i in range(5000))
    snippet = prompt_source(source, "+++ b/alpha.py\n@@ -4000,5 +4000,6 @@\n", "alpha.py")
    assert "target line 4000\n" in snippet and "target line 3100\n" not in snippet
    reviewed = prompt_source(source, "", "beta.py", (3100,))
    assert "target line 3100\n" in reviewed and "target line 4000\n" not in reviewed


def test_context_echo_is_not_inserted_twice():
    following = "".join(f"    entry_{i} = action({i})\n" for i in range(8))
    source = {"src/a.py": "def run():\n" + following}
    edit = {"path": "src/a.py", "old": "def run():\n", "new": "def run():\n    validate()\n" + following}
    diff = build_patch(source, [edit])
    assert b"+    validate()" in diff and b"+    entry_" not in diff
