"""Reviewed reproductions of SQLFluff public development issues."""

CHECKS = {
    "sqlfluff__sqlfluff-2419": (
        "test/rules -k L060",
        """
from sqlfluff.core import Linter
linter = Linter(dialect='ansi', rules=['L060'])
for name in ('IFNULL', 'NVL'):
    result = linter.lint_string(f'SELECT {name}(a, 0) FROM t')
    errors = [v.desc() for v in result.violations if v.rule_code() == 'L060']
    assert errors == [f"Use 'COALESCE' instead of '{name}'."], errors
""",
    ),
    "sqlfluff__sqlfluff-1733": (
        "test/rules -k L036",
        """
import sqlfluff
query = '''WITH example AS (
    SELECT my_id,
        other_thing,
        one_more
    FROM
        my_table
)

SELECT *
FROM example
'''
fixed = sqlfluff.fix(query)
assert fixed.strip() == query.replace('SELECT my_id', 'SELECT\\n        my_id').strip(), repr(fixed)
""",
    ),
    "sqlfluff__sqlfluff-1517": (
        "test/core/parser/grammar_test.py -k 'delimited or sequence'",
        """
from sqlfluff.core import Linter
try:
    Linter(dialect='ansi').lint_string('select id from tbl;;')
except RuntimeError as exc:
    if 'Dropped elements in sequence matching' not in str(exc):
        raise
    raise AssertionError('Extra semicolon crashed the parser') from exc
""",
    ),
    "sqlfluff__sqlfluff-1763": (
        "test/core/linter_test.py -k 'encoding or fix_string'",
        """
from pathlib import Path
from tempfile import TemporaryDirectory
from sqlfluff.core import Linter
with TemporaryDirectory() as folder:
    file = Path(folder) / 'sample.sql'
    query = "select  '→' as label\\n"
    file.write_text(query, encoding='utf8')
    result = Linter(dialect='ansi', rules=['L039']).lint_string(query, fname=str(file), fix=True)
    assert result.fix_string()[1], 'Need a fixable spacing violation'
    result = result._replace(encoding='cp1252')
    try:
        result.persist_tree()
    except UnicodeEncodeError:
        pass
    assert file.read_text(encoding='utf8') == query, 'Unencodable fix wiped the input file'
""",
    ),
}
