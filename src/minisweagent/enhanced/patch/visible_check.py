"""Recognize self-contained checks within the native agent's public bash interface."""

import ast
import hashlib
import re
import shlex

PYTHON = r"python(?:\d+(?:\.\d+)*)?"
TEST_RUNNER = r"(?:pytest|py\.test|unittest|runtests(?:\.py)?|tox|nosetests)"
INVOCATION = r"(?:^|&&|\|\||[;\n])\s*(?:\./)?"
CHECK = re.compile(INVOCATION + rf"(?:{PYTHON}\s+(?:-m\s+)?)?{TEST_RUNNER}\b")
PYTHON_RUN = re.compile(INVOCATION + PYTHON + r"(?=\s|$)")
TESTBED = re.compile(r"^cd\s+(?:/testbed|'/testbed'|\"/testbed\")\s*(?:&&\s*|\n\s*)")
INLINE = re.compile(PYTHON + r"""\s+-c\s+(?:'[^']*'|"[^"$\x60\\]*")""")
HEREDOC = re.compile(PYTHON + r"""(?:\s+-)?[ \t]*<<[ \t]*(['"])(\w+)\1[ \t]*\n(.*?)\n\2""", re.S)
FOCUSED_TEST = re.compile(rf"(?:{PYTHON} -m )?(?:pytest|py\.test|unittest) [\w:./=\[\] -]+")


def check_id(command: str) -> str:
    return "check-" + hashlib.sha256(command.encode()).hexdigest()[:16]


def replayable_check(command: str) -> tuple[str, bool]:
    """Return the literal invocation and whether the agent explicitly selected it."""
    body = TESTBED.sub("", command.strip(), count=1)
    first, _, rest = body.partition("\n")
    marked = first.strip() == "# C_CHECK"
    if marked:
        body = TESTBED.sub("", rest.strip(), count=1)
    if FOCUSED_TEST.fullmatch(body) and ("::" in body or ".py" in body):
        return body, marked
    if doc := HEREDOC.fullmatch(body):
        # An earlier delimiter would make the remainder shell commands.
        if doc[2] in doc[3].splitlines():
            return "", marked
        source = doc[3]
    elif INLINE.fullmatch(body):
        source = shlex.split(body)[-1]
    else:
        return "", marked
    try:
        program = ast.parse(source)
    except (SyntaxError, ValueError):
        return "", marked
    return (body if any(isinstance(n, ast.Assert) for n in ast.walk(program)) else ""), marked
