"""Run inside a fresh, offline container. Input is one source file and a fixed suite of public or held-out examples."""

import json
import sys
import traceback
from pathlib import Path


def main():
    spec = json.load(sys.stdin)
    path = Path("/tmp/subject.py")
    path.write_text(spec["source"], encoding="utf-8")
    namespace = {}
    exec(compile(spec["source"], str(path), "exec"), namespace)
    statuses = {}
    for name, arg, expected in spec["tests"]:
        node = f"test_behavior.py::test_{name}"
        try:
            actual = namespace[spec["symbol"]](arg)
            assert actual == expected, f"{spec['symbol']}({arg!r}) returned {actual!r}, expected {expected!r}"
        except Exception as exc:
            statuses[node] = "FAILED"
            traceback.print_exc(file=sys.stdout)
            print(f"FAILED {node} - {type(exc).__name__}: {exc}", flush=True)
        else:
            statuses[node] = "PASSED"
    print("A7_RESULT " + json.dumps(statuses), flush=True)
    return int("FAILED" in statuses.values())


if __name__ == "__main__":
    raise SystemExit(main())
