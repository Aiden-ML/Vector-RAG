"""Validate scoped SELECT statements and enforce bounded read-only execution."""

from dataclasses import dataclass
from hashlib import sha256

import sqlglot
from dlt.common import json as dlt_json
from pydantic import SecretStr
from sqlalchemy import inspect
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import traverse_scope

from .core.config import Settings
from .core.errors import VectorError
from .external_db import TableAccess, read_engine

ROW_LIMIT = 200
MAX_RESULT_BYTES = 4 * 1024**2
SAFE_FUNCTIONS = {
    "ABS",
    "AVG",
    "CASE",
    "CAST",
    "CEIL",
    "CHAR_LENGTH",
    "COALESCE",
    "CONCAT",
    "COUNT",
    "CURRENT_DATE",
    "CURRENT_TIME",
    "CURRENT_TIMESTAMP",
    "DATE",
    "DATE_TRUNC",
    "DAY",
    "DENSE_RANK",
    "EXTRACT",
    "FLOOR",
    "GREATEST",
    "IF",
    "IFNULL",
    "JSON_EXTRACT",
    "JSON_EXTRACT_SCALAR",
    "LEAST",
    "LEFT",
    "LENGTH",
    "LOWER",
    "MAX",
    "MIN",
    "MONTH",
    "NULLIF",
    "RANK",
    "REPLACE",
    "RIGHT",
    "ROUND",
    "ROW_NUMBER",
    "SUBSTRING",
    "SUM",
    "TIMESTAMP_TRUNC",
    "TRIM",
    "UPPER",
    "YEAR",
}


@dataclass(frozen=True)
class CheckedSQL:
    statement: str
    audit_sql: str
    tables: frozenset[tuple[str, str]]


def blocked_sql(sql: str) -> str:
    """Represent disallowed statements in the audit without retaining untrusted text."""
    return "BLOCKED sha256=" + sha256(sql.encode()).hexdigest()


def _reject() -> VectorError:
    return VectorError(
        "sql_blocked", "Only safe SELECT queries over allowlisted tables are permitted", 422
    )


def check_select(sql: str, dialect: str, allowlist: list[TableAccess]) -> CheckedSQL:
    """Compile a single SELECT and cap its result at 200 rows."""
    try:
        parsed = sqlglot.parse(sql, read=dialect)
        if len(parsed) != 1 or not isinstance(parsed[0], exp.Select):
            raise _reject()
        tree = parsed[0]
        for node in tree.walk():
            node.pop_comments()
            if isinstance(
                node,
                (
                    exp.DDL,
                    exp.DML,
                    exp.Into,
                    exp.Lock,
                    exp.Command,
                    exp.Dot,
                    exp.Parameter,
                    exp.SessionParameter,
                    exp.Placeholder,
                    exp.TableSample,
                    exp.SetOperation,
                    exp.Hint,
                    exp.Operator,
                    exp.UserDefinedFunction,
                ),
            ):
                raise _reject()
            if isinstance(node, exp.With) and node.args.get("recursive"):
                raise _reject()
            if isinstance(node, exp.DataType) and node.this == exp.DataType.Type.USERDEFINED:
                raise _reject()
            if isinstance(node, exp.Func):
                if (
                    isinstance(node, exp.Anonymous)
                    and node.name.upper() == "NOW"
                    and not node.expressions
                ):
                    continue
                if node.sql_name() not in SAFE_FUNCTIONS:
                    raise _reject()
        allowed = {(table.schema_name, table.table_name) for table in allowlist}
        tables = set()
        base_tables = set()
        for scope in traverse_scope(tree):
            for node, source in scope.selected_sources.values():
                if isinstance(source, exp.Table):
                    if source.catalog or not isinstance(source.this, exp.Identifier):
                        raise _reject()
                    name = (
                        source.name
                        if source.this.args.get("quoted") or dialect == "mysql"
                        else source.name.lower()
                    )
                    schema = source.db
                    if (
                        schema
                        and dialect == "postgres"
                        and not source.args["db"].args.get("quoted")
                    ):
                        schema = schema.lower()
                    matches = [
                        (ns, table)
                        for ns, table in allowed
                        if table == name and (not schema or ns == schema)
                    ]
                    if len(matches) != 1:
                        raise _reject()
                    schema, table = matches[0]
                    source.set("db", exp.Identifier(this=schema, quoted=True))
                    source.set("this", exp.Identifier(this=table, quoted=True))
                    tables.add(id(node))
                    base_tables.add((schema, table))
                elif isinstance(node, exp.Table):
                    if node.db or node.catalog or not isinstance(node.this, exp.Identifier):
                        raise _reject()
                    tables.add(id(node))
        if not tables or any(id(table) not in tables for table in tree.find_all(exp.Table)):
            raise _reject()
        limit = tree.args.get("limit")
        if limit is not None and (
            not isinstance(limit, exp.Limit)
            or not isinstance(limit.expression, exp.Literal)
            or not limit.expression.is_int
            or int(limit.expression.this) < 0
        ):
            raise _reject()
        if limit is None or int(limit.expression.this) > ROW_LIMIT:
            tree = tree.limit(ROW_LIMIT)
        statement = tree.sql(dialect=dialect, comments=False)
        audit = tree.transform(
            lambda node: exp.Placeholder() if isinstance(node, exp.Literal) else node
        )
        return CheckedSQL(
            statement, audit.sql(dialect=dialect, comments=False), frozenset(base_tables)
        )
    except (SqlglotError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise _reject() from None


def run_read_query(settings: Settings, dsn: SecretStr, sql: CheckedSQL) -> dict:
    """Execute a validated SELECT in a read-only session with a five-second timeout."""
    engine, _ = read_engine(settings, dsn)
    try:
        with engine.connect() as connection, connection.begin():
            inspection = inspect(connection)
            for schema in {schema for schema, _ in sql.tables}:
                available = set(inspection.get_table_names(schema))
                if any(
                    table not in available for namespace, table in sql.tables if namespace == schema
                ):
                    raise _reject()
            with connection.execution_options(yield_per=32, no_parameters=True).exec_driver_sql(
                sql.statement
            ) as result:
                columns = list(result.keys())
                rows = []
                bytes_read = 0
                for row in result.fetchmany(ROW_LIMIT):
                    encoded = dlt_json.dumps(list(row))
                    bytes_read += len(encoded.encode())
                    if bytes_read > MAX_RESULT_BYTES:
                        raise VectorError("query_result_limit", "Query results exceed 4 MiB", 422)
                    rows.append(dlt_json.loads(encoded))
                return {"columns": columns, "rows": rows}
    finally:
        engine.dispose()
