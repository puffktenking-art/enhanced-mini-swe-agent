set -euo pipefail
test "$(pwd)" = /testbed
[[ "$base" =~ ^[a-f0-9]{40}$ ]]

# Keep the public commit and its tree in a fresh object database.
scratch="$(mktemp -d)"
trap 'rm -rf -- "$scratch"' EXIT
git rev-list --objects --no-object-names -1 "$base" | git pack-objects --stdout > "$scratch/base.pack"
git init -q "$scratch/repo"
printf '%s\n' "$base" > "$scratch/repo/.git/shallow"
git -C "$scratch/repo" index-pack --stdin < "$scratch/base.pack" >/dev/null
git -C "$scratch/repo" config core.filemode false
printf '%s\n' "$base" > "$scratch/repo/.git/HEAD"
git -C "$scratch/repo" read-tree "$base"

# Preserve ignored build dependencies from the official image.
git -c core.hooksPath=/dev/null -c advice.detachedHead=false checkout --quiet --force --detach "$base"
git clean -ffd
mv .git "$scratch/image-git"
mv "$scratch/repo/.git" .git
test "$(git rev-parse HEAD)" = "$base"
test "$(git rev-list --count HEAD)" = 1
test -z "$(git status --porcelain)"
