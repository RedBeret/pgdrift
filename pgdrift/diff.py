"""
Schema diff logic for pgdrift.

Compares two SnapshotModels and returns a DiffResult with every change
categorized as BREAKING, ADDITIVE, INFORMATIONAL, or SCHEMA-LEVEL.

The category judgment is opinionated:
  BREAKING    — changes that will break existing app code without migration work
  ADDITIVE    — safe changes (new table, nullable column with default, new index)
  INFORMATIONAL — changes that are usually harmless but worth knowing about
  SCHEMA-LEVEL  — enum type additions/removals, which live outside individual tables
"""

from __future__ import annotations

from pgdrift.models import DiffEntry, DiffResult, SnapshotModel


def _entry(category: str, object_type: str, table: str | None, name: str, detail: str) -> DiffEntry:
    return DiffEntry(
        category=category, object_type=object_type, table=table, name=name, detail=detail
    )


def _diff_columns(baseline_table, current_table, qualified: str) -> list[DiffEntry]:
    entries: list[DiffEntry] = []
    b_cols = baseline_table.column_map()
    c_cols = current_table.column_map()

    # Dropped columns — always BREAKING
    for name in sorted(set(b_cols) - set(c_cols)):
        entries.append(_entry("BREAKING", "column", qualified, name, "column dropped"))

    # New columns
    for name in sorted(set(c_cols) - set(b_cols)):
        col = c_cols[name]
        # A new column is BREAKING if it's NOT NULL with no default
        # (existing rows would violate the constraint)
        if not col.nullable and col.default is None:
            entries.append(
                _entry(
                    "BREAKING",
                    "column",
                    qualified,
                    name,
                    "new NOT NULL column with no default — existing rows violate constraint",
                )
            )
        else:
            entries.append(_entry("ADDITIVE", "column", qualified, name, "new column"))

    # Changed columns
    for name in sorted(set(b_cols) & set(c_cols)):
        b, c = b_cols[name], c_cols[name]

        # Each check is independent — co-occurring changes (e.g. type AND
        # nullability changed in the same migration) must all be reported.
        if b.data_type != c.data_type:
            entries.append(
                _entry(
                    "BREAKING",
                    "column",
                    qualified,
                    name,
                    f"type changed: {b.data_type!r} → {c.data_type!r}",
                )
            )

        if b.nullable and not c.nullable:
            entries.append(
                _entry(
                    "BREAKING",
                    "column",
                    qualified,
                    name,
                    "nullable → NOT NULL (existing NULL rows would violate constraint)",
                )
            )

        if not b.nullable and c.nullable:
            entries.append(
                _entry(
                    "ADDITIVE",
                    "column",
                    qualified,
                    name,
                    "NOT NULL relaxed to nullable",
                )
            )

        if b.default != c.default:
            entries.append(
                _entry(
                    "INFORMATIONAL",
                    "column",
                    qualified,
                    name,
                    f"default changed: {b.default!r} → {c.default!r}",
                )
            )

        # varchar(N) width changes: same data_type, different char_max_length.
        # Narrowing can truncate existing data — BREAKING. Widening is safe.
        if (
            b.char_max_length is not None
            and c.char_max_length is not None
            and c.char_max_length < b.char_max_length
        ):
            entries.append(
                _entry(
                    "BREAKING",
                    "column",
                    qualified,
                    name,
                    f"varchar length narrowed: {b.char_max_length} → {c.char_max_length}",
                )
            )
        elif (
            b.char_max_length is not None
            and c.char_max_length is not None
            and c.char_max_length > b.char_max_length
        ):
            entries.append(
                _entry(
                    "ADDITIVE",
                    "column",
                    qualified,
                    name,
                    f"varchar length widened: {b.char_max_length} → {c.char_max_length}",
                )
            )

    return entries


def _diff_constraints(baseline_table, current_table, qualified: str) -> list[DiffEntry]:
    entries: list[DiffEntry] = []

    # Primary key changes
    b_pk = set(baseline_table.primary_key)
    c_pk = set(current_table.primary_key)
    if b_pk != c_pk:
        entries.append(
            _entry(
                "BREAKING",
                "constraint",
                qualified,
                "primary_key",
                f"PK changed: {sorted(b_pk)} → {sorted(c_pk)}",
            )
        )

    # Unique constraints
    b_uq = baseline_table.unique_constraints
    c_uq = current_table.unique_constraints
    for name in sorted(set(b_uq) - set(c_uq)):
        entries.append(
            _entry("BREAKING", "constraint", qualified, name, "unique constraint dropped")
        )
    for name in sorted(set(c_uq) - set(b_uq)):
        entries.append(_entry("ADDITIVE", "constraint", qualified, name, "new unique constraint"))

    # Check constraints
    b_ck = baseline_table.check_constraints
    c_ck = current_table.check_constraints
    for name in sorted(set(b_ck) - set(c_ck)):
        entries.append(
            _entry("BREAKING", "constraint", qualified, name, "check constraint dropped")
        )
    for name in sorted(set(c_ck) - set(b_ck)):
        entries.append(_entry("ADDITIVE", "constraint", qualified, name, "new check constraint"))
    for name in sorted(set(b_ck) & set(c_ck)):
        if b_ck[name] != c_ck[name]:
            entries.append(
                _entry(
                    "INFORMATIONAL",
                    "constraint",
                    qualified,
                    name,
                    f"check clause changed: {b_ck[name]!r} → {c_ck[name]!r}",
                )
            )

    return entries


def _diff_indexes(baseline_table, current_table, qualified: str) -> list[DiffEntry]:
    entries: list[DiffEntry] = []
    b_idx = {ix.index_name: ix for ix in baseline_table.indexes}
    c_idx = {ix.index_name: ix for ix in current_table.indexes}

    for name in sorted(set(b_idx) - set(c_idx)):
        entries.append(_entry("INFORMATIONAL", "index", qualified, name, "index dropped"))
    for name in sorted(set(c_idx) - set(b_idx)):
        entries.append(_entry("ADDITIVE", "index", qualified, name, "new index"))

    # Same name in both snapshots — compare the definition, not just the name.
    # A same-named index whose columns changed, whose UNIQUE flag flipped, or
    # whose access method changed would otherwise go completely undetected.
    for name in sorted(set(b_idx) & set(c_idx)):
        b, c = b_idx[name], c_idx[name]

        if b.columns != c.columns:
            entries.append(
                _entry(
                    "BREAKING",
                    "index",
                    qualified,
                    name,
                    f"index columns changed: {b.columns} → {c.columns}",
                )
            )

        if b.unique != c.unique:
            if b.unique and not c.unique:
                entries.append(
                    _entry(
                        "BREAKING",
                        "index",
                        qualified,
                        name,
                        "index lost UNIQUE constraint",
                    )
                )
            else:
                entries.append(
                    _entry(
                        "ADDITIVE",
                        "index",
                        qualified,
                        name,
                        "index gained UNIQUE constraint",
                    )
                )

        if b.index_type != c.index_type:
            entries.append(
                _entry(
                    "INFORMATIONAL",
                    "index",
                    qualified,
                    name,
                    f"index type changed: {b.index_type} → {c.index_type}",
                )
            )

    return entries


def _diff_enums(baseline: SnapshotModel, current: SnapshotModel) -> list[DiffEntry]:
    entries: list[DiffEntry] = []
    b_enums = baseline.enums
    c_enums = current.enums

    for name in sorted(set(b_enums) - set(c_enums)):
        entries.append(_entry("SCHEMA-LEVEL", "enum", None, name, "enum type dropped"))
    for name in sorted(set(c_enums) - set(b_enums)):
        entries.append(_entry("SCHEMA-LEVEL", "enum", None, name, "new enum type"))
    for name in sorted(set(b_enums) & set(c_enums)):
        b_vals, c_vals = b_enums[name], c_enums[name]
        removed = sorted(set(b_vals) - set(c_vals))
        added = sorted(set(c_vals) - set(b_vals))
        if removed:
            entries.append(
                _entry(
                    "BREAKING",
                    "enum",
                    None,
                    name,
                    f"enum values removed: {removed}",
                )
            )
        if added:
            entries.append(
                _entry(
                    "ADDITIVE",
                    "enum",
                    None,
                    name,
                    f"new enum values: {added}",
                )
            )

    return entries


def compute_diff(baseline: SnapshotModel, current: SnapshotModel) -> DiffResult:
    """Compare two snapshots and return a categorized DiffResult."""
    entries: list[DiffEntry] = []

    b_tables = baseline.tables
    c_tables = current.tables

    # Dropped tables
    for name in sorted(set(b_tables) - set(c_tables)):
        entries.append(_entry("BREAKING", "table", None, name, "table dropped"))

    # New tables
    for name in sorted(set(c_tables) - set(b_tables)):
        entries.append(_entry("ADDITIVE", "table", None, name, "new table"))

    # Tables present in both — diff their internals
    for name in sorted(set(b_tables) & set(c_tables)):
        entries.extend(_diff_columns(b_tables[name], c_tables[name], name))
        entries.extend(_diff_constraints(b_tables[name], c_tables[name], name))
        entries.extend(_diff_indexes(b_tables[name], c_tables[name], name))

    # Enum-level diffs
    entries.extend(_diff_enums(baseline, current))

    return DiffResult(
        baseline_captured_at=baseline.captured_at,
        current_captured_at=current.captured_at,
        entries=entries,
    )
