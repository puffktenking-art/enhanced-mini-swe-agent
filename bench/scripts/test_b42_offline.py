"""Split, scoring, and integrity checks. These tests do not retrieve any Test cases."""

import pytest
from b42_offline import same_or_write
from b42_scoring import changes, metrics, targets
from b42_sources import read, split_tasks


def test_sampling_is_stable_and_blind():
    def task(repo, number):
        return {
            "repo": repo,
            "instance_id": f"{repo}-{number}",
            "base_commit": f"{number:040x}",
            "problem_statement": "public",
            "patch": "private",
            "test_patch": "private",
        }

    dev = [task("dev", i) for i in range(23)]
    test = [task(f"repo{i % 12}", i) for i in range(300)]
    previous = {t["instance_id"] for t in dev[:10]}
    selected = split_tasks(dev, test, previous)
    assert selected == split_tasks(dev, list(reversed(test)), previous)
    assert not previous.intersection(t["instance_id"] for t in selected["dev13"])
    assert len(selected["dev13"]) == 13
    assert len(selected["test30"]) == 30
    assert len({t["repo"] for t in selected["test30"]}) == 12
    assert all(
        set(t) == {"repo", "instance_id", "base_commit", "problem_statement"}
        for tasks in selected.values()
        for t in tasks
    )


def test_exact_method_and_inner_insert(tmp_path):
    (tmp_path / "a.py").write_text("class A:\n    def run(self):\n        return 1\n\ndef run():\n    return 2\n")
    patch = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -2,2 +2,3 @@
     def run(self):
+        print(1)
         return 1
@@ -6 +7 @@
-    return 2
+    return 3
diff --git a/tests/test_a.py b/tests/test_a.py
--- a/tests/test_a.py
+++ b/tests/test_a.py
@@ -1 +1 @@
-bad
+good
"""
    assert changes(patch)["a.py"] == {2.5, 6, 6.5}
    assert targets(tmp_path, patch) == (
        ["a.py"],
        [("a.py", "A.run", 2), ("a.py", "run", 5)],
        [],
    )


def test_hit_vs_recall_and_unmapped():
    hits = [
        {"path": "a.py", "symbol": "g", "start_line": 3},
        {"path": "a.py", "symbol": "f", "start_line": 1},
    ]
    m = metrics(hits, [("a.py", "f", 1), ("b.py", "f", 1)], "function")
    assert m["function_hit@1"] == 0 and m["function_hit@3"] == 1
    assert m["function_recall@8"] == 0.5 and m["function_mrr@8"] == 0.5
    assert metrics(hits, [], "function")["function_hit@3"] is None
    assert metrics(hits, ["a.py", "b.py"], "file")["file_recall@8"] == 0.5


def test_freeze_blocks_changes(tmp_path):
    file = tmp_path / "freeze.json"
    same_or_write(file, {"a": 1})
    with pytest.raises(ValueError, match="Frozen settings"):
        same_or_write(file, {"a": 2})
    assert read(file) == {"a": 1}
