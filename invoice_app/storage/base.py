"""Source selection and the transaction contract used by inventory services.

Catalog queries, drafts, posting and recovery share this connection contract.
Only deterministic Python services see it; it is never an agent tool.
"""

from dataclasses import dataclass
from contextlib import contextmanager
from contextvars import ContextVar
import os
from pathlib import Path
from typing import Any, Protocol, TYPE_CHECKING, runtime_checkable

from dotenv import load_dotenv

if TYPE_CHECKING:
    from invoice_app.invoice_models import CatalogCheck, CatalogProduct, InvoiceProposal
    from invoice_app.invoice_posting import PostingResult
    from invoice_app.invoice_quarantine import QuarantineResult
    from invoice_app.review_drafts import ReviewDraft


PROJECT_DIR = Path(__file__).resolve().parents[2]
_selected_store = ContextVar("selected_inventory_store", default=None)


@contextmanager
def using_store(store):
    """Bind existing services to a client's source, without changing the environment."""
    token = _selected_store.set(store)
    try:
        yield
    finally:
        _selected_store.reset(token)


class StorageError(RuntimeError):
    """A source is unavailable, changed, or unsafe to write."""


class StoreCursor(Protocol):
    rowcount: int

    def execute(self, query: str, *parameters: Any) -> Any: ...
    def fetchone(self) -> Any: ...
    def fetchall(self) -> list: ...
    def __iter__(self): ...


class StoreConnection(Protocol):
    def cursor(self) -> StoreCursor: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...
    def __enter__(self) -> "StoreConnection": ...
    def __exit__(self, *exception) -> None: ...


@runtime_checkable
class InventoryStore(Protocol):
    """One transaction boundary for catalog, drafts, posting and history.

    Existing lookup/review/posting functions are the domain API. All their reads
    and writes use this store, so adapters do not implement another match policy.
    """

    identity: str

    def connect(self) -> StoreConnection: ...
    def catalog(self, proposal: "InvoiceProposal") -> "CatalogCheck": ...
    def search(self, query: str, *, limit: int = 30) -> list["CatalogProduct"]: ...
    def duplicate(self, supplier_id: int, invoice_number: str) -> dict[str, Any]: ...
    def load_draft(self, draft_id: str) -> "ReviewDraft": ...
    def post(self, proposal: "InvoiceProposal", **review: Any) -> "PostingResult": ...
    def quarantine(self, source_path: str | Path, **review: Any) -> "QuarantineResult": ...
    def reconcile(self, draft_id: str) -> tuple[str, ...]: ...
    def inventory(self, *, limit: int = 200) -> list[dict[str, object]]: ...
    def history(self, *, limit: int = 200) -> list[dict[str, object]]: ...


class StoreOperations:
    """Bind the existing domain services to one selected source, without forks."""

    def catalog(self, proposal):
        from invoice_app.inventory_lookup import check_invoice_catalog
        return check_invoice_catalog(proposal, settings=self)

    def search(self, query, *, limit=30):
        from invoice_app.inventory_views import search_catalog_products
        return search_catalog_products(query, settings=self, limit=limit)

    def duplicate(self, supplier_id, invoice_number):
        from invoice_app.inventory_lookup import check_duplicate
        return check_duplicate(supplier_id, invoice_number, settings=self)

    def load_draft(self, draft_id):
        from invoice_app.review_drafts import load_draft
        return load_draft(draft_id, settings=self)

    def post(self, proposal, **review):
        from invoice_app.invoice_posting import post_invoice
        return post_invoice(proposal, settings=self, **review)

    def quarantine(self, source_path, **review):
        from invoice_app.invoice_quarantine import quarantine_invoice
        return quarantine_invoice(source_path, settings=self, **review)

    def reconcile(self, draft_id):
        from invoice_app.review_drafts import reconcile_draft
        return reconcile_draft(draft_id, settings=self)

    def inventory(self, *, limit=200):
        from invoice_app.inventory_views import load_inventory
        return load_inventory(settings=self, limit=limit)

    def history(self, *, limit=200):
        from invoice_app.inventory_views import load_invoice_history
        return load_invoice_history(settings=self, limit=limit)


@dataclass(frozen=True)
class StorageSettings:
    source: str
    path: Path | None = None

    def __post_init__(self):
        if self.source not in {"sqlite", "json", "excel", "sqlserver"}:
            raise StorageError("Unsupported inventory source.")
        if self.source != "sqlserver" and self.path is None:
            raise StorageError("A local inventory path is required.")
        if self.path is not None:
            path = self.path if self.path.is_absolute() else PROJECT_DIR / self.path
            path = path.resolve()
            if str(path).startswith("\\\\"):
                raise StorageError("File inventory sources must be on a private local disk, not a network share.")
            suffixes = {"sqlite": {".db", ".sqlite", ".sqlite3"}, "json": {".json"}, "excel": {".xlsx"}}
            if self.source == "sqlserver" or path.suffix.lower() not in suffixes[self.source]:
                raise StorageError("INVENTORY_PATH has the wrong extension for this source.")
            object.__setattr__(self, "path", path)

    @classmethod
    def from_environment(cls):
        load_dotenv()
        source = os.getenv("INVENTORY_SOURCE", "").strip().lower()
        if not source:
            if os.getenv("SQL_SERVER", "").strip() or os.getenv("SQL_DATABASE", "").strip():
                raise StorageError("Existing SQL settings found. Set INVENTORY_SOURCE=sqlserver explicitly; no source was switched.")
            source = "sqlite"
        if source not in {"sqlite", "json", "excel", "sqlserver"}:
            raise StorageError("INVENTORY_SOURCE must be sqlite, excel, json or sqlserver.")
        if source == "sqlserver":
            return cls(source)
        raw_path = os.getenv("INVENTORY_PATH", "").strip()
        if not raw_path and source != "sqlite":
            raise StorageError("Set INVENTORY_PATH for Excel or JSON storage.")
        path = Path(raw_path) if raw_path else Path("data/inventory.sqlite3")
        return cls(source, path)


def get_store(settings=None) -> InventoryStore:
    """Select without opening/creating a source or importing optional drivers."""
    if settings is None and _selected_store.get() is not None:
        return _selected_store.get()
    from invoice_app.database import DatabaseSettings
    from invoice_app.storage.sql_store import SQLiteStore, SQLServerStore

    if isinstance(settings, InventoryStore):
        return settings
    if isinstance(settings, DatabaseSettings):
        return SQLServerStore(settings)
    settings = settings or StorageSettings.from_environment()
    if not isinstance(settings, StorageSettings):
        raise StorageError("Unsupported inventory settings.")
    if settings.source == "sqlserver":
        return SQLServerStore(DatabaseSettings.from_environment())
    assert settings.path is not None
    if settings.source == "sqlite":
        return SQLiteStore(settings.path)
    from invoice_app.storage.file_store import FileStore
    return FileStore(settings.source, settings.path)


def source_identity(settings=None) -> str:
    return get_store(settings).identity


def main():
    """Explicit local setup only. Never initialize from a UI read or upload."""
    import argparse
    from contextlib import closing
    from invoice_app.access import require_permission
    from invoice_app.storage.sql_store import SQLiteStore, SQLServerStore, initialize_sqlite, open_sqlite
    from invoice_app.storage.file_store import export_state, replace_state

    parser = argparse.ArgumentParser(description="Initialize a NEW local inventory or inspect its status.")
    parser.add_argument("action", choices=("initialize", "status"))
    args = parser.parse_args()
    try:
        store = get_store()
        if isinstance(store, SQLServerStore):
            raise StorageError("Use python -m invoice_app.database for explicit SQL Server setup/status.")
        if args.action == "status":
            with closing(store.connect()) as connection:
                cursor = connection.cursor()
                cursor.execute("SELECT Version, StoreId, Revision FROM dbo.StoreMetadata WHERE Id=1")
                print(f"{store.identity}: version/identity/revision {cursor.fetchone()}")
            return
        require_permission("review")
        store.path.parent.mkdir(parents=True, exist_ok=True)
        if store.path.exists():
            raise StorageError("The source already exists. Initialization never overwrites or migrates it.")
        from filelock import FileLock
        import tempfile
        temporary = None
        with FileLock(str(store.path) + ".lock", timeout=10):
            if store.path.exists():
                raise StorageError("The source already exists.")
            try:
                if isinstance(store, SQLiteStore):
                    with tempfile.NamedTemporaryFile(dir=store.path.parent, suffix=".sqlite3", delete=False) as handle:
                        temporary = Path(handle.name)
                    with closing(open_sqlite(temporary)) as raw:
                        initialize_sqlite(raw)
                    with temporary.open("rb+") as handle:
                        os.fsync(handle.fileno())
                    os.link(temporary, store.path)
                else:
                    with closing(open_sqlite()) as raw:
                        initialize_sqlite(raw)
                        replace_state(store.path, store.source, export_state(raw), raw, None)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        print(f"Initialized {store.identity}. Existing sources were not converted.")
    except Exception as error:
        message = str(error) if isinstance(error, StorageError) else "Local setup failed. Check dependencies, permissions, file locks and source configuration."
        parser.exit(1, message + "\n")


if __name__ == "__main__":
    main()
