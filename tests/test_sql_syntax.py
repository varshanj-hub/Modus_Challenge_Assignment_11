"""Every embedded SQL statement must parse against real PostgreSQL grammar.

This catches the class of bug that otherwise only appears at runtime against a
live database — malformed WHERE clauses, bad CTE syntax, missing commas.
"""

import re
from pathlib import Path

import pglast
import pytest

ROOT = Path(__file__).resolve().parent.parent
SQL_START = re.compile(r"^\s*(SELECT|INSERT|UPDATE|DELETE|WITH)\b", re.I)
# A real statement always has one of these; prose docstrings do not.
SQL_BODY = re.compile(r"\b(FROM|INTO|SET|VALUES)\b", re.I)


def normalise(sql: str) -> str:
    """Replace driver placeholders and f-string slots with parseable literals."""
    sql = re.sub(r"\{(\w+)\}", "", sql)          # f-string clause slots
    sql = re.sub(r"%\((\w+)\)s", "1", sql)       # named placeholders
    sql = sql.replace("%s", "1")                 # positional placeholders
    return sql


def collect() -> list[tuple[str, str]]:
    found = []
    for path in sorted(ROOT.joinpath("pxrs").rglob("*.py")):
        text = path.read_text()
        for block in re.findall(r'"""(.*?)"""', text, re.S):
            stripped = block.strip()
            if SQL_START.match(stripped) and SQL_BODY.search(stripped):
                found.append((f"{path.name}:{stripped[:40]}", stripped))
    return found


STATEMENTS = collect()


def test_statements_were_found():
    assert len(STATEMENTS) > 10, "SQL extraction found suspiciously little"


@pytest.mark.parametrize("label,sql", STATEMENTS,
                         ids=[s[0] for s in STATEMENTS])
def test_sql_parses(label, sql):
    pglast.parse_sql(normalise(sql))


def test_schema_file_parses():
    sql = ROOT.joinpath("db", "01_schema.sql").read_text()
    assert len(pglast.parse_sql(sql)) > 30
