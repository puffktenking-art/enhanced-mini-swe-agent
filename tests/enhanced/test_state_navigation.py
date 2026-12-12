import pytest

from minisweagent.enhanced.guidance import TRACE, guidance
from minisweagent.enhanced.repository.retrieval import RepositoryIndex
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.repository.v4.state import BUDGET, _accessor, owner_note

CODE = """class Component:
    def attach_to_owner(self, obj):
        self.owner = obj

    @property
    def enclosing(self):
        'long documentation'
        ptr = self
        while ptr.owner:
            ptr = ptr.owner
        return ptr

class Embedded(Component):
    def attach_to_owner(self, obj):
        super().attach_to_owner(obj)
        self.option = obj.defaults
"""


def test_only_accessors_with_observable_result():
    assert _accessor("def a(self):\n    return self.cache") == "return self.cache"
    assert not _accessor("def x(self, value): self.value=value")
    assert not _accessor("class _Unknown: pass")
    assert not _accessor("def unfinished(self):")
    assert not _accessor("def a(self):\n" + ("    x = 1\n" * 16) + "    return self.cache")


def test_navigate_existing_accessors_only_on_an_added_fallback(tmp_path):
    enc = local_encoding()
    if not enc:
        pytest.skip("Requires o200k_base")
    (tmp_path / "engine.py").write_text(CODE + "\n".join(f"\ndef another_{i}(): return {i}" for i in range(10)))
    (tmp_path / "helpers.py").write_text("\n".join(f"def owner_{i}(obj): return obj.defaults" for i in range(9)))
    hints = guidance(
        RepositoryIndex.create(tmp_path, "one"),
        "Embedded.attach_to_owner(obj) raises when obj.defaults is missing",
        TRACE,
    )
    diff = "+++ b/engine.py\n+        self.option = getattr(obj,'defaults',None)"
    # Ensure a linked method is available independently of the top list's truncation.
    link = next(iter(hints.follow.sources.symbols["Component.enclosing"]))
    address = f"reads base state: {link.path}:{link.line} {link.symbol}"
    note = owner_note(hints.follow, (link,), address, diff)
    assert "while ptr.owner" in note and "long documentation" not in note
    assert len(enc.encode_ordinary(note)) <= BUDGET
    assert not owner_note(hints.follow, (link,), address, diff.replace("engine.py", "helpers.py"))
    assert not owner_note(hints.follow, (link,), address, diff.replace("+        ", "-        "))
    assert not owner_note(hints.follow, (link,), "", diff)
