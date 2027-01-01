"""Portable, parameterized SQL Server connection helpers."""

from __future__ import annotations

import os
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Iterator

from dotenv import load_dotenv

from invoice_app.access import require_permission


PROJECT_DIR = Path(__file__).resolve().parent.parent
SCHEMA_PATH = PROJECT_DIR / "sql" / "schema.sql"
SCHEMA_VERSION = 4
MIGRATION_PATHS = tuple(PROJECT_DIR / "sql" / "migrations" / name for name in (
    "001_supplier_mapping_provenance.sql", "002_agent_runs.sql",
    "003_processed_invoice_uniqueness.sql", "004_review_drafts.sql",
))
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


def connect_sqlserver(
    settings: DatabaseSettings | None = None,
    database: str | None = None,
    *,
    autocommit: bool = False,
):
    """Open a connection using settings outside source code."""

    require_permission("read")
    try:
        import pyodbc
    except ImportError:
        raise DatabaseConfigurationError("Install requirements-sqlserver.txt to use SQL Server.") from None
    active_settings = settings or DatabaseSettings.from_environment()
    try:
        return pyodbc.connect(
            active_settings.connection_string(database), timeout=10, autocommit=autocommit,
        )
    except pyodbc.Error:
        raise DatabaseConfigurationError("SQL connection failed. Check transport and credentials locally.") from None


def connect(settings=None, database=None, *, autocommit=False):
    """Open the selected inventory source; schema commands stay SQL-specific."""
    require_permission("read")
    if database is not None or autocommit:
        return connect_sqlserver(settings, database, autocommit=autocommit)
    from invoice_app.storage.base import get_store
    return get_store(settings).connect()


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
    """Initialize an empty database only. Never upgrade a populated database."""

    active_settings = settings or DatabaseSettings.from_environment()
    if not SCHEMA_PATH.is_file():
        raise DatabaseConfigurationError(f"Schema file not found: {SCHEMA_PATH}")

    with closing(connect(active_settings)) as connection, connection:
        cursor = connection.cursor()
        _lock_schema(cursor)
        cursor.execute(
            "SELECT (SELECT COUNT(*) FROM sys.tables WHERE is_ms_shipped = 0) "
            "+ (SELECT COUNT(*) FROM sys.sequences)"
        )
        if cursor.fetchone()[0]:
            raise DatabaseConfigurationError("Database is not empty; use the ordered migration command.")
        for batch in _schema_batches(SCHEMA_PATH.read_text(encoding="utf-8")):
            cursor.execute(batch)
        _validate_schema(cursor, SCHEMA_VERSION)
        connection.commit()


def _validate_schema(cursor, version):
    """Reject missing base objects or an inconsistent claimed migration baseline.

    This is a minimal installation guard, not a replacement for isolated SQL
    constraint, provenance, concurrency and recovery acceptance checks.
    """
    for name in ("Suppliers", "Products", "SupplierProductCodes", "Invoices",
                 "InvoiceLines", "ProcessingIssues", "InternalSkuSequence"):
        cursor.execute("SELECT OBJECT_ID(?)", f"dbo.{name}")
        if cursor.fetchone()[0] is None:
            raise DatabaseConfigurationError(f"Required schema object is missing: dbo.{name}.")
    conditions = (
        "EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID(N'dbo.SupplierProductCodes') "
        "AND name = N'SourceInvoiceId' AND is_nullable = 0) AND EXISTS "
        "(SELECT 1 FROM sys.foreign_keys WHERE parent_object_id = OBJECT_ID(N'dbo.SupplierProductCodes') "
        "AND name = N'FK_SupplierProductCodes_SourceInvoice' AND is_disabled = 0 AND is_not_trusted = 0)",
        "OBJECT_ID(N'dbo.AgentRuns', N'U') IS NOT NULL",
        "EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.Invoices') "
        "AND name = N'UX_Invoices_Processed_Supplier_InvoiceNumber' "
        "AND is_unique = 1 AND has_filter = 1 AND is_disabled = 0)",
        "OBJECT_ID(N'dbo.ReviewDrafts', N'U') IS NOT NULL AND EXISTS "
        "(SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.ReviewDrafts') "
        "AND name = N'IX_ReviewDrafts_Status' AND is_disabled = 0)",
    )
    for number, condition in enumerate(conditions, 1):
        cursor.execute(f"SELECT CASE WHEN {condition} THEN 1 ELSE 0 END")
        if bool(cursor.fetchone()[0]) != (number <= version):
            raise DatabaseConfigurationError(
                f"Schema does not match version {version} at migration {number:03d}; "
                "inspect the isolated database before choosing a baseline."
            )


def migrate_schema(settings: DatabaseSettings | None = None, *, baseline_version: int | None = None) -> int:
    """Explicit operator action; run ordered pending migrations in one transaction.

    Legacy databases require an inspected, explicitly selected baseline. Nothing
    infers provenance or silently labels a historical migration as completed.
    """
    if baseline_version is not None and (type(baseline_version) is not int
                                         or not 0 <= baseline_version <= SCHEMA_VERSION):
        raise DatabaseConfigurationError("Baseline version must be an integer from 0 to 4.")
    with closing(connect(settings)) as connection, connection:
        cursor = connection.cursor()
        _lock_schema(cursor)
        cursor.execute("SELECT OBJECT_ID(N'dbo.SchemaVersion', N'U')")
        if cursor.fetchone()[0] is None:
            if baseline_version is None:
                raise DatabaseConfigurationError(
                    "Unversioned database: inspect its migrations, then provide --baseline-version."
                )
            _validate_schema(cursor, baseline_version)
            cursor.execute(_version_table_sql())
            cursor.execute("INSERT INTO dbo.SchemaVersion (Id, Version) VALUES (1, ?)", baseline_version)
            version = baseline_version
        else:
            if baseline_version is not None:
                raise DatabaseConfigurationError("Database is already versioned; omit --baseline-version.")
            cursor.execute("SELECT Version FROM dbo.SchemaVersion WITH (UPDLOCK, HOLDLOCK) WHERE Id = 1")
            row = cursor.fetchone()
            if row is None or not 0 <= row[0] <= SCHEMA_VERSION:
                raise DatabaseConfigurationError("Schema version is missing or unsupported; inspect before changing it.")
            version = int(row[0])
            _validate_schema(cursor, version)
        for number in range(version + 1, SCHEMA_VERSION + 1):
            for batch in _schema_batches(MIGRATION_PATHS[number - 1].read_text(encoding="utf-8")):
                cursor.execute(batch)
            _validate_schema(cursor, number)
            cursor.execute("UPDATE dbo.SchemaVersion SET Version = ? WHERE Id = 1", number)
        connection.commit()
    return SCHEMA_VERSION


def _version_table_sql():
    return (
        "CREATE TABLE dbo.SchemaVersion ("
        "Id INT NOT NULL CONSTRAINT PK_SchemaVersion PRIMARY KEY CHECK (Id = 1), "
        "Version INT NOT NULL CHECK (Version >= 0))"
    )


def _lock_schema(cursor):
    # pyodbc can already have opened a transaction. Nesting BEGIN would leave
    # setup uncommitted after commit(), and closing would roll it all back.
    # Ensure one transaction for the application lock without nesting it.
    cursor.execute(
        "SET XACT_ABORT ON; IF @@TRANCOUNT = 0 BEGIN TRANSACTION; "
        "DECLARE @result int; EXEC @result = sys.sp_getapplock "
        "@Resource=N'InvoiceAssistantSchema', @LockMode=N'Exclusive', "
        "@LockOwner=N'Transaction', @LockTimeout=10000; "
        "IF @result < 0 THROW 50001, 'Schema migration lock unavailable.', 1;"
    )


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


def main():
    """Manual setup only; Streamlit never calls this command or migrates on start."""
    import argparse
    parser = argparse.ArgumentParser(description="Explicit SQL Server setup. Use an isolated database first.")
    parser.add_argument("action", choices=("initialize", "migrate", "status"))
    parser.add_argument("--baseline-version", type=int)
    arguments = parser.parse_args()
    if arguments.baseline_version is not None and arguments.action != "migrate":
        parser.error("--baseline-version is only valid with migrate")
    try:
        import pyodbc
        if arguments.action == "initialize":
            apply_schema()
            print(f"Initialized schema version {SCHEMA_VERSION}.")
        elif arguments.action == "migrate":
            print(f"Schema version {migrate_schema(baseline_version=arguments.baseline_version)}.")
        else:
            with closing(connect(DatabaseSettings.from_environment())) as connection, connection:
                cursor = connection.cursor()
                cursor.execute("SELECT OBJECT_ID(N'dbo.SchemaVersion', N'U')")
                if cursor.fetchone()[0] is None:
                    print("Unversioned: inspect migration history before migrating.")
                else:
                    cursor.execute("SELECT Version FROM dbo.SchemaVersion WHERE Id = 1")
                    row = cursor.fetchone()
                    print(f"Schema version {row[0] if row else 'MISSING'}.")
    except ImportError:
        parser.exit(1, "Install requirements-sqlserver.txt to use SQL Server.\n")
    except DatabaseConfigurationError as error:
        parser.exit(1, f"{error}\n")
    except pyodbc.Error:
        # ODBC errors may contain connection details; inspect locally as operator.
        parser.exit(1, "SQL setup failed. Check database selection, schema baseline, permissions and transport locally.\n")


if __name__ == "__main__":
    main()
