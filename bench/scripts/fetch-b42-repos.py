"""Fetch missing B4.2 source snapshots through a GitHub mirror into the frozen cache.

Only fills D:\\projects\\nlp\\cache\\b42-repos\\<rev>.tar.gz; never touches frozen code.
Verifies the GitHub pax header comment equals the commit, same check b42_sources uses.
"""

import json
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(r"D:\projects\nlp")
CACHE = ROOT / "cache/b42-repos"
MIRRORS = ("", "https://gh-proxy.com/")
MANIFEST = ROOT / "bench/runs/b42-dev13-test30/test30.json"


def valid(path, rev):
    try:
        with tarfile.open(path, "r:gz") as archive:
            return archive.pax_headers.get("comment") == rev
    except (tarfile.TarError, OSError):
        return False


def fetch(repo, rev):
    path = CACHE / f"{rev}.tar.gz"
    if path.exists() and valid(path, rev):
        return "cached"
    part = path.with_suffix(".part")
    target = f"https://codeload.github.com/{repo}/tar.gz/{rev}"
    for mirror in MIRRORS:
        for attempt in (1, 2):
            result = subprocess.run(
                ["curl.exe", "-q", "-fsSL", "--proto", "=https", "--retry", "1",
                 "--connect-timeout", "15", "--max-time", "600",
                 "-o", str(part), mirror + target],
                capture_output=True, text=True,
            )
            if result.returncode == 0 and valid(part, rev):
                part.replace(path)
                return f"ok {mirror or 'direct'}"
            print(f"    retry {mirror or 'direct'} attempt {attempt}: rc={result.returncode}", flush=True)
    return "failed"


def main(manifest=MANIFEST):
    CACHE.mkdir(parents=True, exist_ok=True)
    tasks = json.loads(Path(manifest).read_text(encoding="utf-8-sig"))
    seen, missing = set(), 0
    for index, task in enumerate(tasks, 1):
        repo, rev = task["repo"], task["base_commit"]
        if rev in seen:
            continue
        seen.add(rev)
        print(f"[{index}/{len(tasks)}] {repo} {rev[:8]}", flush=True)
        state = fetch(repo, rev)
        print(f"  {state}", flush=True)
        if state == "failed":
            missing += 1
    total = len(seen)
    print(f"DONE snapshots={total} failed={missing}", flush=True)
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
