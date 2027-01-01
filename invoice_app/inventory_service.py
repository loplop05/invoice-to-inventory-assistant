"""Small deterministic services used by the inventory posting workflow."""

from __future__ import annotations

from typing import Any
from invoice_app.storage.sql_store import LocalCursor, identifier_matches, lock_hint


def generate_internal_sku(connection: Any) -> str:
    """Return the next visible NEW-###### SKU inside an active SQL connection.

    The caller must keep this connection open and insert the new product before
    committing. SQL Server's sequence makes concurrent callers receive different
    numbers. Sequence values can have gaps after a rollback; uniqueness matters
    more than gap-free numbering for internal identifiers.
    """

    cursor = connection.cursor()
    for _ in range(10):
        if isinstance(cursor, LocalCursor):
            cursor.execute("UPDATE dbo.InternalSkuSequence SET NextValue=NextValue+1 WHERE Id=1 RETURNING NextValue-1")
        else:
            cursor.execute("SELECT NEXT VALUE FOR dbo.InternalSkuSequence")
        next_number = int(cursor.fetchone()[0])
        if next_number > 999999:
            raise RuntimeError("No internal NEW-###### SKU numbers remain.")

        candidate = f"NEW-{next_number:06d}"
        cursor.execute(
            f"SELECT ProductId, InternalSKU FROM dbo.Products{lock_hint(cursor)}",
        )
        if not identifier_matches(cursor, 1, candidate, "Internal SKU"):
            return candidate

    raise RuntimeError("Could not find an unused internal SKU after ten attempts.")
