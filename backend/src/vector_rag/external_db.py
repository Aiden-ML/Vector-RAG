"""Connect to explicitly authorized PostgreSQL and MySQL databases."""

import socket
from ipaddress import ip_address, ip_network
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import URL, Engine, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.pool import NullPool

from .api_support import Input
from .core.config import Settings
from .core.errors import VectorError

Identifier = str
NAME_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]{0,62}$"


class TableAccess(Input):
    schema_name: Identifier = Field(pattern=NAME_PATTERN)
    table_name: Identifier = Field(pattern=NAME_PATTERN)
    watermark: Identifier | None = Field(default=None, pattern=NAME_PATTERN)
    index_mode: Literal["batch", "rows"] = "batch"


class ConnectionInput(Input):
    name: str = Field(min_length=1, max_length=200)
    dsn: SecretStr
    tables: list[TableAccess] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_tables(self):
        keys = {(table.schema_name, table.table_name) for table in self.tables}
        if len(keys) != len(self.tables):
            raise ValueError("Duplicate allowlisted tables")
        return self


Dialect = Literal["postgres", "mysql"]
DRIVERS = {
    "postgresql": "postgresql+psycopg",
    "postgresql+psycopg": "postgresql+psycopg",
    "mysql": "mysql+pymysql",
    "mysql+pymysql": "mysql+pymysql",
}
SYSTEM_SCHEMAS = {"pg_catalog", "information_schema", "mysql", "sys", "performance_schema"}


def parse_dsn(dsn: SecretStr) -> tuple[URL, Dialect]:
    """Validate external DSN structure and normalize the SQLAlchemy driver."""
    try:
        url = make_url(dsn.get_secret_value())
        driver = DRIVERS[url.drivername]
        if not url.host or not url.database or not url.username or url.query:
            raise ValueError
        return url.set(drivername=driver), "postgres" if driver.startswith(
            "postgresql"
        ) else "mysql"
    except (ArgumentError, KeyError, ValueError, TypeError):
        raise VectorError(
            "invalid_dsn", "Use a PostgreSQL or MySQL DSN with a host, database and user", 422
        ) from None


def validate_tables(url: URL, dialect: Dialect, tables: list[TableAccess]) -> None:
    """Keep the allowlist in the connected database and outside system schemas."""
    for table in tables:
        schema = table.schema_name.lower()
        if (
            schema in SYSTEM_SCHEMAS
            or (dialect == "postgres" and schema.startswith("pg_"))
            or (dialect == "mysql" and table.schema_name != url.database)
        ):
            raise VectorError(
                "invalid_table", "The table schema is outside the permitted database", 422
            )


def _resolve(host: str, port: int, settings: Settings) -> str:
    allowed = [
        ip_network(item.strip()) for item in settings.external_db_cidrs.split(",") if item.strip()
    ]
    try:
        addresses = {
            ip_address(result[4][0])
            for result in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        }
    except (OSError, UnicodeError, ValueError):
        raise VectorError(
            "database_unavailable", "External database could not be reached", 503
        ) from None
    usable = sorted(
        str(address)
        for address in addresses
        if not address.is_multicast
        and not address.is_unspecified
        and (address.is_global or any(address in network for network in allowed))
    )
    if not usable:
        raise VectorError(
            "database_host_denied", "External database address is outside allowed networks", 422
        )
    return usable[0]


def read_engine(settings: Settings, dsn: SecretStr) -> tuple[Engine, Dialect]:
    """Build a short-lived, pinned engine with a read-only transaction and timeouts."""
    url, dialect = parse_dsn(dsn)
    port = url.port or (5432 if dialect == "postgres" else 3306)
    address = _resolve(url.host, port, settings)
    production = settings.environment == "production"
    if dialect == "postgres":
        options = {
            "hostaddr": address,
            "connect_timeout": 5,
            "sslmode": "verify-full" if production else "prefer",
        }
    else:
        options = {"connect_timeout": 5, "read_timeout": 7, "write_timeout": 5}
        if production:
            options.update(ssl=True, ssl_verify_cert=True, ssl_verify_identity=True)
        url = url.set(host=address)
    engine = create_engine(
        url.set(port=port), poolclass=NullPool, hide_parameters=True, connect_args=options
    )

    @event.listens_for(engine, "begin")
    def enforce_read_only(connection):
        # dlt sets yield_per before autobegin. Configure the transaction with a
        # regular driver cursor before SQLAlchemy opens the streaming cursor.
        with connection.connection.driver_connection.cursor() as cursor:
            if dialect == "postgres":
                cursor.execute("SET TRANSACTION READ ONLY")
                cursor.execute("SET LOCAL statement_timeout = '5s'")
                cursor.execute("SET LOCAL search_path = pg_catalog")
            else:
                cursor.execute("SET SESSION MAX_EXECUTION_TIME = 5000")
                cursor.execute("START TRANSACTION READ ONLY")

    return engine, dialect


def inspect_schema(settings: Settings, dsn: SecretStr, tables: list[TableAccess]) -> list[dict]:
    """Read only allowlisted base tables and return their column and key metadata."""
    engine, _ = read_engine(settings, dsn)
    try:
        with engine.connect() as connection, connection.begin():
            inspection = inspect(connection)
            names = {}
            result = []
            for spec in tables:
                schema, name = spec.schema_name, spec.table_name
                if schema not in names:
                    names[schema] = set(inspection.get_table_names(schema))
                if name not in names[schema]:
                    raise VectorError(
                        "table_unavailable", "An allowlisted base table could not be found", 422
                    )
                columns = [
                    {
                        "name": column["name"],
                        "data_type": str(column["type"]),
                        "nullable": column["nullable"],
                        "comment": column.get("comment"),
                    }
                    for column in inspection.get_columns(name, schema)
                ]
                if spec.watermark and spec.watermark not in {column["name"] for column in columns}:
                    raise VectorError(
                        "invalid_watermark", "The watermark column does not exist", 422
                    )
                primary = (
                    inspection.get_pk_constraint(name, schema).get("constrained_columns") or []
                )
                foreign = inspection.get_foreign_keys(name, schema)
                comment = inspection.get_table_comment(name, schema).get("text")
                result.append(
                    {
                        **spec.model_dump(),
                        "comment": comment,
                        "columns": columns,
                        "primary_key": primary,
                        "foreign_keys": foreign,
                    }
                )
            return result
    finally:
        engine.dispose()
