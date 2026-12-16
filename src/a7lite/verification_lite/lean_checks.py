"""Local validation and compact feedback for the P22Lean experiment."""
import ast
import re
import shlex


# The original probe runs in an isolated Docker container. Keep its source lines
# intact for traceback classification even when an assert is nested.
PROBE_WRAPPER = """
import ast
tree = ast.parse(open('/tmp/a7_probe.py').read(), filename='probe.py')
observed = set()
def observe(value):
    passed = bool(value)
    observed.add(passed)
    return passed
for node in ast.walk(tree):
    if isinstance(node, ast.Assert) and not isinstance(node.test, ast.Constant):
        node.test = ast.copy_location(
            ast.Call(func=ast.Name(id='_a7_observe', ctx=ast.Load()), args=[node.test], keywords=[]),
            node.test,
        )
exec(compile(ast.fix_missing_locations(tree), 'probe.py', 'exec'),
     {'__name__': '__main__', '_a7_observe': observe})
if observed == {True}:
    print('A7_PROBE_ASSERTIONS_PASSED')
"""

PYTEST_NODE = re.compile(
    r"[\w./-]+\.py(?:::[\w.]+){0,2}(?:\[[\w .,:+=/@-]+\])?"
)
K_FILTER = re.compile(r"[\w. ()*?\[\]-]+")


HARMLESS_PYTEST_FLAGS = {"-q", "-qq", "-v", "-vv", "-s", "-x", "--tb=short", "--tb=line", "--tb=no"}


def pytest_command(body):
    try:
        raw_args = shlex.split(body)
    except ValueError:
        raw_args = []
    args = []
    skip_next = False
    for tok in raw_args:
        if skip_next:
            args.append(tok)
            skip_next = False
            continue
        if tok in HARMLESS_PYTEST_FLAGS:
            continue
        args.append(tok)
        if tok == "-k":
            skip_next = True
    if len(args) in (1, 3) and PYTEST_NODE.fullmatch(args[0]):
        target = args[0].split("::", 1)[0]
        if not target.startswith(("/", "-")) and ".." not in target.split("/"):
            if len(args) == 1:
                return "python -m pytest -q --disable-warnings --tb=short -- " + shlex.quote(args[0])
            if args[1] == "-k" and args[2].strip() and K_FILTER.fullmatch(args[2]):
                return ("python -m pytest -q --disable-warnings --tb=short -k "
                        + shlex.quote(args[2]) + " -- " + shlex.quote(args[0]))
    raise ValueError("Use one relative pytest node, optionally with a parameter ID or -k 'expression'.")


def shorten_output(output, limit=1400):
    if len(output) <= limit:
        return output
    anchor = re.search(r"(?m)^(?:E\s+|FAILED\s|[\w.]+(?:Error|Exception):)", output)
    if not anchor:
        return "...[clipped]...\n" + output[-(limit - 16):]
    start = max(0, anchor.start() - 380)
    prefix = "...[clipped]...\n" if start else ""
    tail_start = len(output) - 160
    stop = start + limit - len(prefix) - 176
    if stop >= tail_start:
        return prefix + output[start:]
    return prefix + output[start:stop] + "\n...[clipped]...\n" + output[tail_start:]
