"""Local SQLite persistence and small, explicit SQL dialect differences.

There is no SQL parser or ORM here. Existing services still own all decisions;
only limit/returning/locking/Decimal syntax differs between the two databases.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import sqlite3
from typing import TYPE_CHECKING
from uuid import uuid4

from invoice_app.storage.base import StorageError, StoreOperations
from invoice_app.invoice_models import normalize_identifier

if TYPE_CHECKING:
    from invoice_app.database import DatabaseSettings


def valid_decimal(value, scale=4, positive=0):
    if value is None:
        return 0
    try:
        number = Decimal(str(value))
        return int(number.is_finite() and number >= 0 and (not positive or number > 0)
                   and number < Decimal(10) ** (18 - scale)
                   and number == number.quantize(Decimal(10) ** -scale))
    except (InvalidOperation, ValueError):
        return 0


def decimal_add(left, right):
    result = Decimal(left) + Decimal(right)
    if not valid_decimal(str(result), 3):
        raise StorageError("The resulting stock quantity exceeds the supported decimal range.")
    return format(result, "f")


# TEXT affinity is deliberate: SQLite NUMERIC affinity performs binary floating
# point arithmetic. Decimal validation and addition are registered Python UDFs.
SCHEMA = """
CREATE TABLE dbo.StoreMetadata (
    Id INTEGER PRIMARY KEY CHECK(Id=1), Version INTEGER NOT NULL CHECK(Version=1),
    StoreId TEXT NOT NULL, Revision INTEGER NOT NULL CHECK(Revision>=0));
CREATE TABLE dbo.InternalSkuSequence (Id INTEGER PRIMARY KEY CHECK(Id=1), NextValue INTEGER NOT NULL CHECK(NextValue>0));
INSERT INTO dbo.InternalSkuSequence VALUES (1, 1);
CREATE TABLE dbo.Suppliers (
    SupplierId INTEGER PRIMARY KEY AUTOINCREMENT, SupplierName TEXT NOT NULL UNIQUE,
    CreatedAt TEXT NOT NULL DEFAULT (SYSUTCDATETIME()));
CREATE TABLE dbo.Products (
    ProductId INTEGER PRIMARY KEY AUTOINCREMENT, InternalSKU TEXT NOT NULL UNIQUE,
    ProductName TEXT NOT NULL, Barcode TEXT UNIQUE,
    QuantityOnHand TEXT NOT NULL DEFAULT '0' CHECK(valid_decimal(QuantityOnHand,3,0)),
    PurchaseCost TEXT CHECK(PurchaseCost IS NULL OR valid_decimal(PurchaseCost,4,0)),
    SellingPrice TEXT CHECK(SellingPrice IS NULL OR valid_decimal(SellingPrice,4,0)),
    IsActive INTEGER NOT NULL DEFAULT 1 CHECK(IsActive IN (0,1)),
    CreatedAt TEXT NOT NULL DEFAULT (SYSUTCDATETIME()));
CREATE TABLE dbo.Invoices (
    InvoiceId INTEGER PRIMARY KEY AUTOINCREMENT, SupplierId INTEGER REFERENCES Suppliers,
    SupplierNameText TEXT, InvoiceNumber TEXT, InvoiceDate TEXT,
    OriginalFileName TEXT NOT NULL, StoredFilePath TEXT NOT NULL,
    Status TEXT NOT NULL DEFAULT 'Uploaded' CHECK(Status IN ('Uploaded','Processing','Quarantined','Processed','Duplicate','Failed')),
    DuplicateOfInvoiceId INTEGER REFERENCES Invoices, UploadedAt TEXT NOT NULL DEFAULT (SYSUTCDATETIME()));
CREATE UNIQUE INDEX dbo.ProcessedInvoice ON Invoices(SupplierId,InvoiceNumber)
    WHERE Status='Processed' AND SupplierId IS NOT NULL AND InvoiceNumber IS NOT NULL;
CREATE TABLE dbo.SupplierProductCodes (
    SupplierProductCodeId INTEGER PRIMARY KEY AUTOINCREMENT,
    SupplierId INTEGER NOT NULL REFERENCES Suppliers, ProductId INTEGER NOT NULL REFERENCES Products,
    SupplierSKU TEXT NOT NULL, SourceInvoiceId INTEGER NOT NULL REFERENCES Invoices,
    UNIQUE(SupplierId,SupplierSKU));
CREATE TABLE dbo.AgentRuns (
    AgentRunId INTEGER PRIMARY KEY AUTOINCREMENT, InvoiceId INTEGER REFERENCES Invoices,
    ModelName TEXT, ResponseId TEXT, ProposalJson TEXT,
    ToolCallsJson TEXT NOT NULL CHECK(json_valid(ToolCallsJson)),
    ValidationIssuesJson TEXT NOT NULL CHECK(json_valid(ValidationIssuesJson)),
    FinalStatus TEXT NOT NULL CHECK(FinalStatus IN ('Processed','Duplicate','Quarantined','Failed')),
    ErrorText TEXT, CreatedAt TEXT NOT NULL DEFAULT (SYSUTCDATETIME()));
CREATE TABLE dbo.InvoiceLines (
    InvoiceLineId INTEGER PRIMARY KEY AUTOINCREMENT, InvoiceId INTEGER NOT NULL REFERENCES Invoices,
    LineNumber INTEGER NOT NULL CHECK(LineNumber>0), ProductId INTEGER REFERENCES Products,
    RawProductName TEXT NOT NULL, SupplierItemCode TEXT, Barcode TEXT,
    Quantity TEXT CHECK(Quantity IS NULL OR valid_decimal(Quantity,3,1)),
    UnitPurchaseCost TEXT CHECK(UnitPurchaseCost IS NULL OR valid_decimal(UnitPurchaseCost,4,0)),
    Status TEXT NOT NULL DEFAULT 'Pending' CHECK(Status IN ('Pending','Ready','Posted','Skipped','Quarantined')),
    UNIQUE(InvoiceId,LineNumber));
CREATE TABLE dbo.ProcessingIssues (
    ProcessingIssueId INTEGER PRIMARY KEY AUTOINCREMENT, InvoiceId INTEGER NOT NULL REFERENCES Invoices,
    InvoiceLineId INTEGER REFERENCES InvoiceLines, IssueType TEXT NOT NULL, Description TEXT NOT NULL,
    DetectedValue TEXT, MissingFields TEXT,
    Status TEXT NOT NULL DEFAULT 'Open' CHECK(Status IN ('Open','Resolved')),
    CreatedAt TEXT NOT NULL DEFAULT (SYSUTCDATETIME()), ResolvedAt TEXT);
CREATE TABLE dbo.ReviewDrafts (
    DraftId TEXT PRIMARY KEY NOT NULL, SourcePath TEXT NOT NULL UNIQUE, SourceHash TEXT NOT NULL CHECK(length(SourceHash)=64),
    OriginalFileName TEXT NOT NULL, SnapshotJson TEXT NOT NULL CHECK(json_valid(SnapshotJson) AND length(CAST(SnapshotJson AS BLOB))<=1000000),
    Actor TEXT, Status TEXT NOT NULL DEFAULT 'Uploaded' CHECK(Status IN ('Uploaded','PendingReview','Processed','Duplicate','Quarantined')),
    Version INTEGER NOT NULL DEFAULT 1 CHECK(Version>0), InvoiceId INTEGER REFERENCES Invoices,
    TargetPath TEXT, FileReady INTEGER NOT NULL DEFAULT 0 CHECK(FileReady IN (0,1)),
    AgentRunId INTEGER REFERENCES AgentRuns, CreatedAt TEXT NOT NULL DEFAULT (SYSUTCDATETIME()),
    UpdatedAt TEXT NOT NULL DEFAULT (SYSUTCDATETIME()),
    CHECK((Status IN ('Uploaded','PendingReview') AND InvoiceId IS NULL AND TargetPath IS NULL)
       OR (Status IN ('Processed','Duplicate','Quarantined') AND InvoiceId IS NOT NULL AND TargetPath IS NOT NULL)));
CREATE INDEX dbo.DraftStatus ON ReviewDrafts(Status,UpdatedAt);
CREATE UNIQUE INDEX dbo.InternalSkuKey ON Products(normalize_identifier(InternalSKU));
CREATE UNIQUE INDEX dbo.BarcodeKey ON Products(normalize_identifier(Barcode)) WHERE Barcode IS NOT NULL;
CREATE UNIQUE INDEX dbo.SupplierSkuKey ON SupplierProductCodes(SupplierId,normalize_identifier(SupplierSKU));
CREATE UNIQUE INDEX dbo.InvoiceNumberKey ON Invoices(SupplierId,normalize_identifier(InvoiceNumber))
    WHERE Status='Processed' AND SupplierId IS NOT NULL AND InvoiceNumber IS NOT NULL;
"""

TABLES = ("StoreMetadata", "InternalSkuSequence", "Suppliers", "Products", "Invoices",
          "SupplierProductCodes", "AgentRuns", "InvoiceLines", "ProcessingIssues", "ReviewDrafts")


def open_sqlite(path=":memory:"):
    connection = sqlite3.connect(":memory:", isolation_level=None, timeout=10, uri=True)
    try:
        connection.create_function("SYSUTCDATETIME", 0, lambda: datetime.now(timezone.utc).isoformat())
        connection.create_function("valid_decimal", 3, valid_decimal, deterministic=True)
        connection.create_function("decimal_add", 2, decimal_add, deterministic=True)
        connection.create_function("normalize_identifier", 1, normalize_identifier, deterministic=True)
        connection.execute("PRAGMA foreign_keys=ON")
        if path == ":memory:":
            target = path
        else:
            target = Path(path).as_uri() + "?mode=rw"
        connection.execute("ATTACH DATABASE ? AS dbo", (target,))
        return connection
    except Exception:
        connection.close()
        raise


def initialize_sqlite(connection):
    connection.executescript(SCHEMA)
    connection.execute("INSERT INTO dbo.StoreMetadata VALUES (1,1,?,0)", (str(uuid4()),))


class LocalCursor:
    """DB-API parameter convenience only; never rewrites SQL statements."""

    def __init__(self, connection):
        self.connection = connection
        self.raw = connection.raw.cursor()

    def execute(self, query, *parameters):
        if not self.connection.raw.in_transaction:
            self.connection.raw.execute("BEGIN IMMEDIATE")
        if len(parameters) == 1 and isinstance(parameters[0], (tuple, list)):
            parameters = parameters[0]
        values = [str(value) if isinstance(value, Decimal) else
                  value.isoformat() if isinstance(value, (date, datetime)) else value for value in parameters]
        self.raw.execute(query, values)
        return self

    @property
    def rowcount(self):
        return self.raw.rowcount

    def fetchone(self):
        return self.raw.fetchone()

    def fetchall(self):
        return self.raw.fetchall()

    def __iter__(self):
        return iter(self.raw)


class LocalConnection:
    def __init__(self, raw, identity):
        self.raw, self.identity = raw, identity
        if not self.raw.in_transaction:
            self.raw.execute("BEGIN IMMEDIATE")
        self.saved_changes = raw.total_changes

    def cursor(self):
        return LocalCursor(self)

    def commit(self):
        if self.raw.total_changes != self.saved_changes:
            self.raw.execute("UPDATE dbo.StoreMetadata SET Revision=Revision+1 WHERE Id=1")
        self.raw.commit()
        self.saved_changes = self.raw.total_changes

    def rollback(self):
        self.raw.rollback()

    def close(self):
        self.raw.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.close()


@dataclass(frozen=True)
class SQLiteStore(StoreOperations):
    path: Path

    def __post_init__(self):
        object.__setattr__(self, "path", Path(self.path).resolve())

    @property
    def identity(self):
        return "sqlite:" + str(self.path.resolve()).casefold()

    def connect(self):
        from invoice_app.access import require_permission
        require_permission("read")
        if not self.path.is_file():
            raise StorageError("Inventory source is missing. Initialize a new local source explicitly; existing files are never replaced.")
        raw = open_sqlite(self.path)
        try:
            raw.execute("BEGIN IMMEDIATE")
            meta = raw.execute("SELECT Version, StoreId FROM dbo.StoreMetadata WHERE Id=1").fetchone()
            if meta is None or meta[0] != 1:
                raise StorageError("Unsupported local inventory version.")
            return LocalConnection(raw, self.identity + ":" + meta[1])
        except Exception:
            raw.close()
            raise


@dataclass(frozen=True)
class SQLServerStore(StoreOperations):
    settings: "DatabaseSettings"

    @property
    def identity(self):
        return f"sqlserver:{self.settings.server.strip().casefold()}:{self.settings.database.strip().casefold()}"

    def connect(self):
        from invoice_app.database import connect_sqlserver
        return connect_sqlserver(self.settings)


def lock_hint(cursor):
    return "" if isinstance(cursor, LocalCursor) else " WITH (UPDLOCK, HOLDLOCK)"


def select_limited(cursor, columns, body, limit, *parameters):
    if isinstance(cursor, LocalCursor):
        return cursor.execute(f"SELECT {columns} {body} LIMIT ?", *parameters, limit)
    if limit == 1:
        return cursor.execute(f"SELECT TOP 1 {columns} {body}", *parameters)
    return cursor.execute(f"SELECT TOP (?) {columns} {body}", limit, *parameters)


def insert_returning(cursor, table, columns, placeholders, key, *parameters):
    # All fragments are constants from application code, never invoice values.
    if isinstance(cursor, LocalCursor):
        query = f"INSERT INTO dbo.{table} ({columns}) VALUES ({placeholders}) RETURNING {key}"
    else:
        query = f"INSERT INTO dbo.{table} ({columns}) OUTPUT INSERTED.{key} VALUES ({placeholders})"
    cursor.execute(query, *parameters)
    return int(cursor.fetchone()[0])


def cursor_identity(cursor, settings=None):
    if isinstance(cursor, LocalCursor):
        return cursor.connection.identity
    from invoice_app.storage.base import source_identity
    return source_identity(settings)


def identifier_matches(rows, column, value, label):
    """Compare original stored values with exactly the same policy everywhere."""
    key = normalize_identifier(value)
    matches = [row for row in rows if normalize_identifier(row[column]) == key]
    if len(matches) > 1:
        ids = ", ".join(str(row[0]) for row in matches[:10])
        raise StorageError(f"{label} normalization collision in records {ids}. Resolve the catalog/history records; nothing was merged.")
    return matches


def require_unique_identifiers(rows, column, label, *, scope=None):
    seen = {}
    for row in rows:
        if row[column] is None:
            continue
        key = (row[scope] if scope is not None else None, normalize_identifier(row[column]))
        if key in seen:
            raise StorageError(f"{label} normalization collision in records {seen[key]} and {row[0]}. Resolve the records; nothing was merged.")
        seen[key] = row[0]


def validate_identifier_collisions(cursor, *, lock=False):
    """Read-only collision gate. Posting holds these facts until commit/rollback.

    Scans deliberately avoid SQL text equality, LOWER and provider collations.
    The MVP uses coarse SQL Server range locks rather than new SQL migrations.
    """
    hint = lock_hint(cursor) if lock else ""
    cursor.execute(f"SELECT SupplierId, SupplierName FROM dbo.Suppliers{hint}")
    suppliers = [(row[0], row[1].strip()) for row in cursor]
    require_unique_identifiers(suppliers, 1, "Supplier name")
    cursor.execute(f"SELECT InvoiceId, SupplierId, InvoiceNumber FROM dbo.Invoices{hint} "
                   "WHERE Status = 'Processed' AND SupplierId IS NOT NULL AND InvoiceNumber IS NOT NULL")
    require_unique_identifiers(cursor, 2, "Processed invoice number", scope=1)
    cursor.execute(f"SELECT ProductId, InternalSKU, Barcode FROM dbo.Products{hint}")
    products = list(cursor)
    require_unique_identifiers(products, 1, "Internal SKU")
    require_unique_identifiers(products, 2, "Barcode")
    cursor.execute(f"SELECT SupplierProductCodeId, SupplierId, SupplierSKU FROM dbo.SupplierProductCodes{hint}")
    require_unique_identifiers(cursor, 2, "Supplier SKU", scope=1)
