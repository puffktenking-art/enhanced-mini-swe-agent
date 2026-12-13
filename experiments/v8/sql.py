"""Additional SQLFluff development checks for parser, alias and write boundaries."""

CHECKS = {
    "sqlfluff__sqlfluff-1517": r"""
from sqlfluff.core import Linter
from sqlfluff.core.errors import SQLParseError

parser = Linter(dialect="ansi")
for query in ("SELECT 4;", "SELECT ';' AS marker; SELECT 2;", "SELECT 1; -- next\nSELECT 2;"):
    parsed = parser.parse_string(query)
    assert not parsed.violations and parsed.tree.raw == query, (query, parsed.violations)

for prefix, suffix in (
    ("SELECT 4;", ";;"),
    ("SELECT x FROM data; ", ";"),
    ("SELECT 1; -- gap\n", ";"),
    ("SELECT 1;SELECT 2;", ";SELECT 3;"),
):
    query = prefix + suffix
    try:
        parsed = parser.parse_string(query)
    except RuntimeError as exc:
        raise AssertionError(f"Parser lost part of the statement list {query!r}") from exc
    assert len(parsed.violations) == 1, (query, parsed.violations)
    error = parsed.violations[0]
    assert isinstance(error, SQLParseError), type(error)
    assert error.desc().endswith(suffix) and "parse" in error.desc().lower(), (query, error.desc())
    assert prefix not in error.desc(), "The valid prefix should not be blamed for an invalid separator"
    if parsed.tree is not None:
        assert parsed.tree.raw == query, (query, parsed.tree.raw)
""",
    "sqlfluff__sqlfluff-1625": r"""
from click.testing import CliRunner
from sqlfluff.cli.commands import lint
from sqlfluff.core import Linter

query = "SELECT\n   s.amount,\n    s.qty\nFROM sales as s\n"
result = CliRunner().invoke(lint, ["-n", "--dialect", "ansi", "-"], input=query)
assert result.exit_code == 65, (result.exit_code, result.output)
assert all(code in result.output for code in ("L003", "L010", "L031")), result.output
message = next(line.lower() for line in result.output.splitlines() if "L031" in line)
assert "alias" in message and "from" in message, message

ansi = Linter(dialect="ansi", rules=["L031"])
fixed = ansi.lint_string("SELECT t.qty FROM orders AS t", fix=True)
assert fixed.fix_string()[0] == "SELECT orders.qty FROM orders", fixed.fix_string()
tsql = Linter(dialect="tsql", rules=["L031"])
plain = "SELECT src.[quantity] FROM orders AS src"
unchanged = tsql.lint_string(plain, fix=True)
assert not unchanged.violations and unchanged.fix_string()[0] == plain, unchanged.violations
joined = "SELECT o.qty FROM orders AS o JOIN products AS p ON o.sku = p.sku"
for linter in (ansi, tsql):
    report = linter.lint_string(joined, fix=True)
    assert [v.rule_code() for v in report.violations] == ["L031", "L031"], report.violations
    assert report.fix_string()[0] == "SELECT orders.qty FROM orders JOIN products ON orders.sku = products.sku"
""",
    "sqlfluff__sqlfluff-1763": r"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from sqlfluff.core.linter import LintedFile

write = getattr(LintedFile, "_safe_create_replace_file", None)
assert callable(write), "A reusable safe file writer must work without a parsed tree"
cwd = Path.cwd()
with TemporaryDirectory() as folder:
    try:
        os.chdir(folder)
        target = Path("orders.sql")
        initial = "SELECT 'café';\n"
        write(str(target), initial, "cp1252")
        assert target.read_bytes() == initial.encode("cp1252")
        target.chmod(0o640)
        replacement = "SELECT '→';\n"
        write(str(target), replacement, "utf-8")
        assert target.read_bytes() == replacement.encode("utf-8")
        assert target.stat().st_mode & 0o777 == 0o640, "Replacing a file changed its access mode"
        for dest in (target, Path("new.sql")):
            try:
                write(str(dest), replacement, "cp1252")
            except UnicodeEncodeError:
                pass
            else:
                raise AssertionError("Unencodable SQL must be reported to the caller")
            assert target.read_bytes() == replacement.encode("utf-8")
            assert set(Path(".").iterdir()) == {target}, "Failed write created or leaked a file"
        directory = Path("reports")
        directory.mkdir()
        try:
            write(str(directory), initial, "utf-8")
        except OSError:
            pass
        else:
            raise AssertionError("A directory is not a valid replacement target")
        assert directory.is_dir() and set(Path(".").iterdir()) == {directory, target}
    finally:
        os.chdir(cwd)
""",
}

REVIEWS = {
    "sqlfluff__sqlfluff-1517": (
        "At @src/sqlfluff/core/parser/grammar/delimited.py:108 the lookahead constructs mutated_segments "
        "from only the current buffer. After a delimiter, line 158 advances that buffer past the previous "
        "statement. V7 returns a partial match that goes through the generic UnparsableSegment formatter. "
        "With gaps or comments, the missing element after trim_non_code_segments still loses input. "
        "A statement list missing a required item after a previous delimiter deserves a direct SQLParseError "
        "at the offending token with a concise 'Could not parse' diagnostic followed by the unquoted raw "
        "unconsumed suffix. See @src/sqlfluff/core/linter/linter.py:188 for direct error handling. "
        "Keep @src/sqlfluff/core/parser/segments/base.py:821 integrity checking and the ordinary formatter. "
        "Preserve valid trailing delimiters, allow alternatives in nested grammar and avoid literal matching."
    ),
    "sqlfluff__sqlfluff-1625": (
        "The issue is a TSQL single-source query with a qualified, bracketed column. The V7 exception at "
        "@src/sqlfluff/rules/L031.py:199 suppresses any single-table query with ids_refs, including ordinary "
        "ANSI SQL. The ANSI CLI must still report and fix removable aliases even when the projection uses "
        "the alias. At @src/sqlfluff/rules/L031.py:49 obtain the dialect as supplied by BaseRule and use "
        "the parsed FROM structure to restrict the exception to the affected TSQL case. Preserve the "
        "different-table join fixes, self-join exclusions, and unreferenced alias checks. The explicit "
        "description at @src/sqlfluff/rules/L031.py:214 misleadingly mentions only JOIN. Report the "
        "rule's scope for both FROM clauses and join conditions consistently with the rule summary. "
        "Check CLI output as well as API results. Do not branch on table names or the caller."
    ),
    "sqlfluff__sqlfluff-1763": (
        "At @src/sqlfluff/core/linter/linted_file.py:486 separate the file operation from parsing. "
        "Provide a static LintedFile._safe_create_replace_file(fname, write_buff, encoding) supporting "
        "both an absent path and an existing destination. Have persist_tree delegate after suffix selection "
        "and keep its existing boolean contract. V7 puts the logic inline and uses the system temporary "
        "directory for a bare filename, risking a cross-device move. Create a temporary sibling in the "
        "destination directory even for relative paths. Write and close it with the requested encoding, "
        "retain existing permission bits, then atomically replace the destination. Clean up the temporary "
        "file on encoding, write or replace failure and propagate the original exception. Keep the original "
        "bytes intact until the complete write succeeds."
    ),
}
