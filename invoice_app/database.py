"""Portable, parameterized SQL Server connection helpers."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Iterator

import pyodbc
from dotenv import load_dotenv

from invoice_app.access import require_permission


PROJECT_DIR = Path(__file__).resolve().parent.parent
SCHEMA_PATH = PROJECT_DIR / "sql" / "schema.sql"
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class DatabaseConfigurationError(RuntimeError):
    """A missing or unsafe database configuration value."""


def _production():
    environment = os.getenv("APP_ENV", "development").strip().lower()
    if environment not in {"development", "production"}:
        raise DatabaseConfigurationError("APP_ENV must be development or production.")
    return environment == "production"


def _boolean(name, default):
    value = os.getenv(name, default).strip().lower()
    if value not in {"1", "true", "yes", "0", "false", "no"}:
        raise DatabaseConfigurationError(f"{name} must be yes or no.")
    return value in {"1", "true", "yes"}


@dataclass(frozen=True)
class DatabaseSettings:
    server: str
    database: str
    driver: str
    auth: str
    trust_server_certificate: bool
    user: str | None = None
    password: str | None = field(default=None, repr=False)
    encrypt: bool = True

    @classmethod
    def from_environment(cls) -> "DatabaseSettings":
        load_dotenv()
        server = os.getenv("SQL_SERVER", "").strip()
        database = os.getenv("SQL_DATABASE", "").strip()
        driver = os.getenv("SQL_DRIVER", "ODBC Driver 18 for SQL Server").strip()
        auth = os.getenv("SQL_AUTH", "windows").strip().lower()
        trust_server_certificate = _boolean("SQL_TRUST_SERVER_CERTIFICATE", "no")
        encrypt = _boolean("SQL_ENCRYPT", "yes")
        if _production() and (not encrypt or trust_server_certificate):
            raise DatabaseConfigurationError("Production SQL requires encryption and certificate verification.")

        if not server:
            raise DatabaseConfigurationError("Set SQL_SERVER in the environment.")
        if not database or not _SAFE_IDENTIFIER.fullmatch(database):
            raise DatabaseConfigurationError(
                "SQL_DATABASE must be a simple database name using letters, numbers, and underscores."
            )
        if not driver:
            raise DatabaseConfigurationError("Set SQL_DRIVER in the environment.")
        if auth not in {"windows", "sql"}:
            raise DatabaseConfigurationError("SQL_AUTH must be 'windows' or 'sql'.")

        user = os.getenv("SQL_USER", "").strip() or None
        password = os.getenv("SQL_PASSWORD", "") or None
        if auth == "sql" and (not user or password is None):
            raise DatabaseConfigurationError(
                "SQL_USER and SQL_PASSWORD are required when SQL_AUTH=sql."
            )

        return cls(
            server=server,
            database=database,
            driver=driver,
            auth=auth,
            trust_server_certificate=trust_server_certificate,
            user=user,
            password=password,
            encrypt=encrypt,
        )

    def connection_string(self, database: str | None = None) -> str:
        target_database = database or self.database
        if _production() and (not self.encrypt or self.trust_server_certificate):
            raise DatabaseConfigurationError("Production SQL requires encryption and certificate verification.")
        def quoted(value):
            return "{" + str(value).replace("}", "}}") + "}"
        parts = [
            f"DRIVER={quoted(self.driver)}",
            f"SERVER={quoted(self.server)}",
            f"DATABASE={quoted(target_database)}",
            f"Encrypt={'yes' if self.encrypt else 'no'}",
            f"TrustServerCertificate={'yes' if self.trust_server_certificate else 'no'}",
        ]
        if self.auth == "windows":
            parts.append("Trusted_Connection=yes")
        else:
            parts.extend(
                [
                    f"UID={quoted(self.user)}",
                    f"PWD={quoted(self.password)}",
                ]
            )
        return ";".join(parts)


def connect(
    settings: DatabaseSettings | None = None,
    database: str | None = None,
    *,
    autocommit: bool = False,
):
    """Open a connection using settings outside source code."""

    require_permission("read")
    active_settings = settings or DatabaseSettings.from_environment()
    try:
        return pyodbc.connect(
            active_settings.connection_string(database), timeout=10, autocommit=autocommit,
        )
    except pyodbc.Error:
        raise DatabaseConfigurationError("SQL connection failed. Check transport and credentials locally.") from None


def _schema_batches(schema_text: str) -> Iterator[str]:
    for batch in re.split(r"^\s*GO\s*(?:--.*)?$", schema_text, flags=re.IGNORECASE | re.MULTILINE):
        cleaned = batch.strip()
        if cleaned:
            yield cleaned


def ensure_database(settings: DatabaseSettings | None = None) -> None:
    """Create the configured database if it does not exist."""

    active_settings = settings or DatabaseSettings.from_environment()
    with connect(active_settings, database="master", autocommit=True) as connection:
        cursor = connection.cursor()
        cursor.execute("SELECT DB_ID(?)", active_settings.database)
        exists = cursor.fetchone()[0] is not None
        if not exists:
            database_name = active_settings.database.replace("]", "]]" )
            cursor.execute(f"CREATE DATABASE [{database_name}]")


def apply_schema(settings: DatabaseSettings | None = None) -> None:
    """Apply the one-time schema batches to the configured database."""

    active_settings = settings or DatabaseSettings.from_environment()
    if not SCHEMA_PATH.is_file():
        raise DatabaseConfigurationError(f"Schema file not found: {SCHEMA_PATH}")

    with connect(active_settings) as connection:
        cursor = connection.cursor()
        for batch in _schema_batches(SCHEMA_PATH.read_text(encoding="utf-8")):
            cursor.execute(batch)
        connection.commit()


def verify_read(settings: DatabaseSettings | None = None) -> dict[str, object]:
    """Run safe read-only checks and return basic database metadata."""

    with connect(settings) as connection:
        cursor = connection.cursor()
        cursor.execute("SELECT DB_NAME(), @@VERSION")
        database_name, version = cursor.fetchone()
        cursor.execute(
            "SELECT TABLE_SCHEMA, TABLE_NAME "
            "FROM INFORMATION_SCHEMA.TABLES "
            "WHERE TABLE_TYPE = 'BASE TABLE' "
            "ORDER BY TABLE_SCHEMA, TABLE_NAME"
        )
        tables = [f"{row[0]}.{row[1]}" for row in cursor.fetchall()]
    return {
        "database": database_name,
        "version": version,
        "tables": tables,
    }
