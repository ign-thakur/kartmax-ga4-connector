from __future__ import annotations

from typing import Any


def composite_key(
    row: list[Any],
    *,
    key_indices: tuple[int, ...] = (0, 1, 2),
) -> tuple[str, ...]:
    parts: list[str] = []
    for idx in key_indices:
        parts.append(str(row[idx]).strip() if len(row) > idx else "")
    return tuple(parts)


def upsert_data_rows(
    existing: list[list[Any]],
    incoming: list[list[Any]],
    *,
    date_idx: int = 0,
    property_idx: int = 1,
    source_idx: int = 2,
    key_indices: tuple[int, ...] | None = None,
) -> tuple[list[list[Any]], int, int]:
    """Merge incoming rows by composite key. Returns rows, updated, inserted."""
    indices = key_indices if key_indices is not None else (date_idx, property_idx, source_idx)
    rows = [list(r) for r in existing]
    index: dict[tuple[str, ...], int] = {}
    for i, row in enumerate(rows):
        key = composite_key(row, key_indices=indices)
        if all(key):
            index[key] = i

    updated = 0
    inserted = 0
    for nrow in incoming:
        key = composite_key(nrow, key_indices=indices)
        if not all(key):
            continue
        if key in index:
            rows[index[key]] = nrow
            updated += 1
        else:
            index[key] = len(rows)
            rows.append(nrow)
            inserted += 1
    return rows, updated, inserted
