"""Single-writer JSON/Excel stores using the same relational rules as SQLite.

SQLite is only a transaction-local workspace here, not a second persisted store.
The complete inventory/draft/history state is saved in one atomic replacement.
"""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4
from zipfile import ZipFile
from sqlite3 import IntegrityError

from invoice_app.storage.base import StorageError, StoreOperations
from invoice_app.storage.sql_store import TABLES, LocalConnection, initialize_sqlite, open_sqlite


MAX_STORE_BYTES = 64 * 1024 * 1024
MAX_EXPANDED_BYTES = 128 * 1024 * 1024
MAX_ROWS = 200_000
CELL_CHARS = 30_000


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def columns(raw, table):
    return [row[1] for row in raw.execute(f"PRAGMA dbo.table_info({table})")]


def export_state(raw):
    tables = {}
    for table in TABLES:
        names = columns(raw, table)
        tables[table] = [dict(zip(names, row)) for row in raw.execute(f"SELECT * FROM dbo.{table} ORDER BY 1")]
    value = {"format_version": 1, "tables": tables}
    value["checksum"] = sha256(canonical(value).encode("utf-8")).hexdigest()
    return value


def import_state(raw, state):
    """Validate schema, scalar types, constraints, links and revision together."""
    if (not isinstance(state, dict) or set(state) != {"format_version", "tables", "checksum"}
            or type(state["format_version"]) is not int or state["format_version"] != 1
            or not isinstance(state["tables"], dict) or set(state["tables"]) != set(TABLES)):
        raise StorageError("Unsupported or incomplete inventory state layout.")
    expected = sha256(canonical({k: v for k, v in state.items() if k != "checksum"}).encode("utf-8")).hexdigest()
    if expected != state["checksum"]:
        raise StorageError("Inventory was edited outside the app. Restore the saved file; external edits require explicit import/mapping.")
    raw.execute("BEGIN")
    try:
        raw.execute("PRAGMA defer_foreign_keys=ON")
        raw.execute("DELETE FROM dbo.StoreMetadata")
        raw.execute("DELETE FROM dbo.InternalSkuSequence")
        total = 0
        for table in TABLES:
            names = columns(raw, table)
            rows = state["tables"][table]
            if not isinstance(rows, list):
                raise StorageError("An inventory table is not a list.")
            total += len(rows)
            if total > MAX_ROWS:
                raise StorageError("The local file source exceeds its supported row limit.")
            info = {row[1]: row for row in raw.execute(f"PRAGMA dbo.table_info({table})")}
            marks = ",".join("?" for _ in names)
            for row in rows:
                if not isinstance(row, dict) or set(row) != set(names):
                    raise StorageError("Inventory columns do not match the versioned layout.")
                for name, value in row.items():
                    if value is None and (info[name][3] or info[name][5]):
                        raise StorageError("A required inventory value or ID is missing.")
                    expected_type = int if info[name][2] == "INTEGER" else str
                    if value is not None and type(value) is not expected_type:
                        raise StorageError("IDs must be integers and all text/decimals must remain strings in JSON state.")
                raw.execute(f"INSERT INTO dbo.{table} ({','.join(names)}) VALUES ({marks})", [row[n] for n in names])
        if len(state["tables"]["StoreMetadata"]) != 1 or len(state["tables"]["InternalSkuSequence"]) != 1:
            raise StorageError("Missing inventory identity or internal SKU counter.")
        meta = state["tables"]["StoreMetadata"][0]
        from uuid import UUID
        UUID(meta["StoreId"])
        if raw.execute("PRAGMA dbo.foreign_key_check").fetchone():
            raise StorageError("Inventory contains broken references.")
        raw.commit()
    except Exception as error:
        raw.rollback()
        if isinstance(error, IntegrityError):
            keys = ("InternalSkuKey", "BarcodeKey", "SupplierSkuKey", "InvoiceNumberKey")
            reason = "Identifier normalization collision" if any(key in str(error) for key in keys) else "Inventory constraint validation failed"
            raise StorageError(f"{reason}: {error}. Resolve the records; nothing was merged.") from None
        raise


def read_excel(path, raw):
    from openpyxl import load_workbook
    with ZipFile(path) as archive:
        if sum(info.file_size for info in archive.infolist()) > MAX_EXPANDED_BYTES:
            raise StorageError("The workbook expands beyond the supported local limit.")
    workbook = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    try:
        expected = set(TABLES) | {"_Format", "_Text"}
        if set(workbook.sheetnames) != expected:
            raise StorageError("Workbook sheets do not match the app layout. External workbooks require explicit column mapping.")
        chunks, used = {}, set()

        def rows(sheet):
            if (sheet.max_row is not None and sheet.max_row > MAX_ROWS) or (sheet.max_column is not None and sheet.max_column > 30):
                raise StorageError("Workbook dimensions exceed local limits.")
            for number, row in enumerate(sheet.iter_rows(), 1):
                if number > MAX_ROWS or len(row) > 30:
                    raise StorageError("Workbook dimensions exceed local limits.")
                if any(cell.data_type != "s" or not isinstance(cell.value, str) for cell in row):
                    raise StorageError("Every workbook cell must be text; formulas and numeric cells are rejected.")
                yield [cell.value for cell in row]

        text = list(rows(workbook["_Text"]))
        if not text or text[0] != ["Key", "Part", "Value"]:
            raise StorageError("Invalid workbook text-chunk layout.")
        for key, part, value in text[1:]:
            pieces = chunks.setdefault(key, [])
            if part != str(len(pieces)) or len(value) > CELL_CHARS:
                raise StorageError("Workbook text chunks are incomplete or unordered.")
            pieces.append(value)

        def decode(value):
            if value.startswith("@chunk:"):
                key = value[7:]
                if key not in chunks or key in used:
                    raise StorageError("Invalid workbook text reference.")
                used.add(key)
                value = "".join(chunks[key])
            return json.loads(value)

        meta = list(rows(workbook["_Format"]))
        if len(meta) != 2 or meta[0] != ["format_version", "checksum"]:
            raise StorageError("Invalid workbook format marker.")
        state = {"format_version": decode(meta[1][0]), "checksum": decode(meta[1][1]), "tables": {}}
        for table in TABLES:
            iterator = iter(rows(workbook[table]))
            header = next(iterator, [])
            if header != columns(raw, table):
                raise StorageError("Workbook columns require the documented app layout; no fields are guessed.")
            records = []
            for row in iterator:
                if len(row) != len(header) or len(set(header)) != len(header):
                    raise StorageError("Invalid workbook columns.")
                records.append(dict(zip(header, (decode(value) for value in row))))
            state["tables"][table] = records
        if used != set(chunks):
            raise StorageError("Unreferenced workbook text chunks were found.")
        return state
    finally:
        workbook.close()


def write_excel(path, state, raw):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    workbook = Workbook(write_only=True)
    text = workbook.create_sheet("_Text")

    def append(sheet, values):
        cells = []
        for value in values:
            cell = WriteOnlyCell(sheet, value=value)
            cell.data_type = "s"  # Never interpret an invoice string as a formula.
            cells.append(cell)
        sheet.append(cells)

    append(text, ["Key", "Part", "Value"])

    def encode(value):
        encoded = canonical(value)
        if len(encoded) <= CELL_CHARS:
            return encoded
        key = uuid4().hex
        for part, offset in enumerate(range(0, len(encoded), CELL_CHARS)):
            append(text, [key, str(part), encoded[offset:offset + CELL_CHARS]])
        return "@chunk:" + key

    meta = workbook.create_sheet("_Format")
    append(meta, ["format_version", "checksum"])
    append(meta, [encode(state["format_version"]), encode(state["checksum"])])
    for table in TABLES:
        sheet = workbook.create_sheet(table)
        names = columns(raw, table)
        append(sheet, names)
        for record in state["tables"][table]:
            append(sheet, [encode(record[name]) for name in names])
    workbook.save(path)
    workbook.close()


def file_digest(path):
    if path.stat().st_size > MAX_STORE_BYTES:
        raise StorageError("The local inventory file exceeds 64 MB.")
    return sha256(path.read_bytes()).hexdigest()


def replace_state(path, kind, state, raw, expected_digest):
    """Caller holds the sidecar lock. Never replace an externally changed file."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".inventory-", suffix=path.suffix, delete=False) as handle:
            temporary = Path(handle.name)
        if kind == "json":
            temporary.write_text(canonical(state), encoding="utf-8")
        else:
            write_excel(temporary, state, raw)
        if temporary.stat().st_size > MAX_STORE_BYTES:
            raise StorageError("The updated local inventory exceeds 64 MB.")
        with temporary.open("rb+") as handle:
            os.fsync(handle.fileno())
        if expected_digest is None:
            # Hard link creates the initial path atomically and fails if it exists.
            os.link(temporary, path)
        else:
            if file_digest(path) != expected_digest:
                raise StorageError("Inventory changed during this transaction. Reload before acting.")
            if kind == "excel" and path.with_name("~$" + path.name).exists():
                raise StorageError("Close the inventory workbook in Excel before writing.")
            os.replace(temporary, path)
        return file_digest(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class FileConnection(LocalConnection):
    def __init__(self, raw, store, lock, digest):
        self.store, self.lock, self.digest = store, lock, digest
        meta = raw.execute("SELECT StoreId FROM dbo.StoreMetadata WHERE Id=1").fetchone()
        super().__init__(raw, store.identity + ":" + meta[0])

    def commit(self):
        if self.raw.total_changes != self.saved_changes:
            self.raw.execute("UPDATE dbo.StoreMetadata SET Revision=Revision+1 WHERE Id=1")
            state = export_state(self.raw)
            # Validate the complete replacement using the same schema constraints.
            check = open_sqlite()
            try:
                initialize_sqlite(check)
                import_state(check, state)
            finally:
                check.close()
            self.digest = replace_state(self.store.path, self.store.source, state, self.raw, self.digest)
            self.saved_changes = self.raw.total_changes
        self.raw.commit()

    def close(self):
        try:
            super().close()
        finally:
            self.lock.release()


@dataclass(frozen=True)
class FileStore(StoreOperations):
    source: str
    path: Path

    def __post_init__(self):
        if self.source not in {"json", "excel"}:
            raise StorageError("File storage supports only JSON and Excel.")
        object.__setattr__(self, "path", Path(self.path).resolve())

    @property
    def identity(self):
        return self.source + ":" + str(self.path.resolve()).casefold()

    def connect(self):
        from invoice_app.access import require_permission
        require_permission("read")
        from filelock import FileLock
        lock = FileLock(str(self.path) + ".lock", timeout=10)
        raw = None
        try:
            lock.acquire()
            if self.source == "excel" and self.path.with_name("~$" + self.path.name).exists():
                raise StorageError("Close the inventory workbook in Excel before using it.")
            digest = file_digest(self.path)
            raw = open_sqlite()
            initialize_sqlite(raw)
            state = json.loads(self.path.read_text(encoding="utf-8")) if self.source == "json" else read_excel(self.path, raw)
            if file_digest(self.path) != digest:
                raise StorageError("Inventory changed while being read.")
            import_state(raw, state)
            return FileConnection(raw, self, lock, digest)
        except Exception as error:
            if raw is not None:
                raw.close()
            lock.release()
            if isinstance(error, StorageError):
                raise
            raise StorageError("Local inventory is missing, locked, corrupt or has an unsupported layout. No changes were saved.") from None
