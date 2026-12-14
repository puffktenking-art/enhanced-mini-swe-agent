"""Mount over the image repository's Git data before starting any agent process."""
import base64
import gzip
import re
from functools import lru_cache
from pathlib import Path

from .workspace import git

POLICY = "base-tree-only-v1"
GIT_MOUNT = ["--tmpfs", "/testbed/.git:rw,nosuid,nodev,noexec"]
DEFAULT_DATA = Path(__file__).resolve().parents[3] / "benchmark-dev"


@lru_cache(maxsize=8)
def manifest(repo, rev):
    paths = git(repo, "ls-tree", "-rz", "--name-only", rev)
    if not paths:
        raise ValueError("Missing tracked file list")
    return base64.b64encode(gzip.compress(paths, mtime=0)).decode("ascii")


def bootstrap(task, data=DEFAULT_DATA):
    """Stage exactly the pinned tracked paths, including ignored files. Fail closed."""
    rev, tree, name = task["base_commit"], task["tree"], task["instance_id"]
    if not re.fullmatch(r"[\w.-]+__[\w.-]+-\d+", name) or not all(
        re.fullmatch("[0-9a-f]{40}", x) for x in (rev, tree)
    ):
        raise ValueError("Invalid source identity")
    paths = manifest(Path(data) / name / "repo", rev)
    return r"""set -eo pipefail
cd /testbed
grep -q ' /testbed/.git .* - tmpfs ' /proc/self/mountinfo || { echo 'Missing isolated git mount'; exit 91; }
test ! -e .git/HEAD && test ! -e .git/objects || exit 91
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES
git init --quiet --template=
printf %s 'TRACKED_PATHS' | base64 -d | gzip -dc | git -c core.autocrlf=false update-index --add -z --stdin
tree=$(git write-tree)
test "$tree" = 'EXPECTED_TREE' || { echo "Unexpected tree $tree"; exit 92; }
export GIT_AUTHOR_DATE='2000-01-01T00:00:00Z' GIT_COMMITTER_DATE='2000-01-01T00:00:00Z'
commit=$(git -c user.name=Benchmark -c user.email=local@example.invalid commit-tree "$tree" -m "Task snapshot")
git update-ref HEAD "$commit"
test "$(git rev-list --all --count)" = 1
test -z "$(git remote)"
test ! -e .git/objects/info/alternates
git diff --quiet HEAD -- || exit 93
echo A7_TREE_ISOLATED
""".replace("TRACKED_PATHS", paths).replace("EXPECTED_TREE", tree)
