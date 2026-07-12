"""Tests for the diff classification engine.

One test per change category + per change type. Fixtures drive the happy-path
integration test; unit tests use minimal hand-crafted SnapshotModels so
failures are easy to diagnose.
"""

import os

from pgdrift.diff import compute_diff
from pgdrift.models import (
    ColumnSchema,
    Index,
    SnapshotModel,
    TableSchema,
)
from pgdrift.snapshot import load_snapshot

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
BASELINE = os.path.join(FIXTURES, "baseline.json")
AFTER = os.path.join(FIXTURES, "after_migration.json")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _snap(*tables: TableSchema, enums: dict | None = None) -> SnapshotModel:
    """Build a minimal SnapshotModel from TableSchema objects."""
    return SnapshotModel(
        format_version=1,
        captured_at="2025-01-01T00:00:00+00:00",
        db_version="PostgreSQL 16.2",
        connection="postgresql://test@localhost/test",
        tables={f"{t.schema}.{t.name}": t for t in tables},
        enums=enums or {},
    )


def _col(
    name: str,
    dtype: str = "integer",
    nullable: bool = True,
    default: str | None = None,
    char_max_length: int | None = None,
) -> ColumnSchema:
    return ColumnSchema(
        name=name,
        data_type=dtype,
        nullable=nullable,
        default=default,
        char_max_length=char_max_length,
    )


def _idx(name: str, columns: list[str], unique: bool = False, index_type: str = "btree") -> Index:
    return Index(index_name=name, columns=columns, unique=unique, index_type=index_type)


def _table(name: str, cols: list[ColumnSchema], **kwargs) -> TableSchema:
    return TableSchema(schema="public", name=name, columns=cols, **kwargs)


# ---------------------------------------------------------------------------
# Integration test: baseline → after_migration
# ---------------------------------------------------------------------------


def test_fixture_diff_has_expected_categories():
    baseline = load_snapshot(BASELINE)
    current = load_snapshot(AFTER)
    result = compute_diff(baseline, current)

    categories = {e.category for e in result.entries}
    assert "BREAKING" in categories
    assert "ADDITIVE" in categories


def test_fixture_diff_breaking_is_not_null_no_default():
    baseline = load_snapshot(BASELINE)
    current = load_snapshot(AFTER)
    result = compute_diff(baseline, current)

    breaking = [e for e in result.breaking if "internal_code" in e.name]
    assert len(breaking) == 1
    assert "NOT NULL" in breaking[0].detail


def test_fixture_diff_additive_nullable_column():
    baseline = load_snapshot(BASELINE)
    current = load_snapshot(AFTER)
    result = compute_diff(baseline, current)

    additive_cols = [
        e for e in result.additive if e.object_type == "column" and e.name == "weight_kg"
    ]
    assert len(additive_cols) == 1


def test_fixture_diff_new_table_is_additive():
    baseline = load_snapshot(BASELINE)
    current = load_snapshot(AFTER)
    result = compute_diff(baseline, current)

    new_tables = [
        e for e in result.additive if e.object_type == "table" and "change_orders" in e.name
    ]
    assert len(new_tables) == 1


def test_fixture_diff_new_enum_value_is_additive():
    baseline = load_snapshot(BASELINE)
    current = load_snapshot(AFTER)
    result = compute_diff(baseline, current)

    enum_adds = [e for e in result.additive if e.object_type == "enum"]
    assert any("draft" in e.detail for e in enum_adds)


# ---------------------------------------------------------------------------
# Unit tests — BREAKING category
# ---------------------------------------------------------------------------


def test_dropped_column_is_breaking():
    b = _snap(_table("t", [_col("id"), _col("name")]))
    c = _snap(_table("t", [_col("id")]))
    result = compute_diff(b, c)
    assert any(e.category == "BREAKING" and e.name == "name" for e in result.entries)


def test_dropped_table_is_breaking():
    b = _snap(_table("orders", [_col("id")]), _table("parts", [_col("id")]))
    c = _snap(_table("parts", [_col("id")]))
    result = compute_diff(b, c)
    breaking_tables = [e for e in result.breaking if e.object_type == "table"]
    assert any("orders" in e.name for e in breaking_tables)


def test_type_change_is_breaking():
    b = _snap(_table("t", [_col("price", "integer")]))
    c = _snap(_table("t", [_col("price", "text")]))
    result = compute_diff(b, c)
    assert any(e.category == "BREAKING" and "type changed" in e.detail for e in result.entries)


def test_nullable_to_not_null_is_breaking():
    b = _snap(_table("t", [_col("code", nullable=True)]))
    c = _snap(_table("t", [_col("code", nullable=False)]))
    result = compute_diff(b, c)
    assert any(e.category == "BREAKING" and "nullable" in e.detail.lower() for e in result.entries)


def test_new_not_null_no_default_column_is_breaking():
    b = _snap(_table("t", [_col("id")]))
    c = _snap(_table("t", [_col("id"), _col("required_field", nullable=False, default=None)]))
    result = compute_diff(b, c)
    breaking = [e for e in result.breaking if e.name == "required_field"]
    assert len(breaking) == 1


def test_dropped_unique_constraint_is_breaking():
    b = _snap(_table("t", [_col("id"), _col("code")], unique_constraints={"uq_code": ["code"]}))
    c = _snap(_table("t", [_col("id"), _col("code")]))
    result = compute_diff(b, c)
    assert any(e.category == "BREAKING" and "uq_code" in e.name for e in result.entries)


def test_dropped_check_constraint_is_breaking():
    b = _snap(_table("t", [_col("qty")], check_constraints={"ck_qty_pos": "CHECK (qty > 0)"}))
    c = _snap(_table("t", [_col("qty")]))
    result = compute_diff(b, c)
    assert any(e.category == "BREAKING" and "ck_qty_pos" in e.name for e in result.entries)


def test_removed_enum_value_is_breaking():
    b = _snap(_table("t", [_col("id")]), enums={"status": ["active", "retired"]})
    c = _snap(_table("t", [_col("id")]), enums={"status": ["active"]})
    result = compute_diff(b, c)
    breaking_enums = [e for e in result.breaking if e.object_type == "enum"]
    assert any("retired" in e.detail for e in breaking_enums)


# ---------------------------------------------------------------------------
# Unit tests — ADDITIVE category
# ---------------------------------------------------------------------------


def test_new_table_is_additive():
    b = _snap(_table("parts", [_col("id")]))
    c = _snap(_table("parts", [_col("id")]), _table("tags", [_col("id")]))
    result = compute_diff(b, c)
    assert any(e.category == "ADDITIVE" and e.object_type == "table" for e in result.entries)


def test_new_nullable_column_is_additive():
    b = _snap(_table("t", [_col("id")]))
    c = _snap(_table("t", [_col("id"), _col("notes", nullable=True)]))
    result = compute_diff(b, c)
    assert any(e.category == "ADDITIVE" and e.name == "notes" for e in result.entries)


def test_new_not_null_with_default_is_additive():
    b = _snap(_table("t", [_col("id")]))
    c = _snap(_table("t", [_col("id"), _col("active", nullable=False, default="true")]))
    result = compute_diff(b, c)
    assert any(e.category == "ADDITIVE" and e.name == "active" for e in result.entries)


def test_new_index_is_additive():
    idx = Index(index_name="idx_status", unique=False, index_type="btree", columns=["status"])
    b = _snap(_table("t", [_col("id"), _col("status")]))
    c = _snap(_table("t", [_col("id"), _col("status")], indexes=[idx]))
    result = compute_diff(b, c)
    assert any(e.category == "ADDITIVE" and e.object_type == "index" for e in result.entries)


def test_new_enum_value_is_additive():
    b = _snap(_table("t", [_col("id")]), enums={"color": ["red", "blue"]})
    c = _snap(_table("t", [_col("id")]), enums={"color": ["red", "blue", "green"]})
    result = compute_diff(b, c)
    additive_enums = [e for e in result.additive if e.object_type == "enum"]
    assert any("green" in e.detail for e in additive_enums)


# ---------------------------------------------------------------------------
# Unit tests — INFORMATIONAL category
# ---------------------------------------------------------------------------


def test_not_null_to_nullable_is_additive():
    """Relaxing NOT NULL is a safe (ADDITIVE) change — nothing breaks."""
    b = _snap(_table("t", [_col("code", nullable=False)]))
    c = _snap(_table("t", [_col("code", nullable=True)]))
    result = compute_diff(b, c)
    assert any(e.category == "ADDITIVE" and "relaxed" in e.detail for e in result.entries)


def test_default_change_is_informational():
    b = _snap(_table("t", [_col("priority", default="1")]))
    c = _snap(_table("t", [_col("priority", default="5")]))
    result = compute_diff(b, c)
    assert any(
        e.category == "INFORMATIONAL" and "default changed" in e.detail for e in result.entries
    )


def test_dropped_index_is_informational():
    idx = Index(index_name="idx_old", unique=False, index_type="btree", columns=["col"])
    b = _snap(_table("t", [_col("id"), _col("col")], indexes=[idx]))
    c = _snap(_table("t", [_col("id"), _col("col")]))
    result = compute_diff(b, c)
    assert any(e.category == "INFORMATIONAL" and e.object_type == "index" for e in result.entries)


# ---------------------------------------------------------------------------
# Unit tests — co-occurring column changes (Bug 1: elif chain)
# ---------------------------------------------------------------------------


def test_column_type_and_nullable_both_changed():
    """When type AND nullability change together, both diffs must be emitted."""
    b = _snap(_table("orders", [_col("status", "integer", nullable=False)]))
    c = _snap(_table("orders", [_col("status", "text", nullable=True)]))
    result = compute_diff(b, c)

    entries = result.entries
    # Must have at least 2 entries for this column
    col_entries = [e for e in entries if e.name == "status"]
    categories = {e.category for e in col_entries}
    assert "BREAKING" in categories, "type change (integer→text) should be BREAKING"
    assert "ADDITIVE" in categories, "nullable change (NOT NULL→NULL) should be ADDITIVE"


def test_column_type_and_default_both_changed():
    """When type AND default both change, both must be reported."""
    b = _snap(_table("parts", [_col("sku", "integer", default="0")]))
    c = _snap(_table("parts", [_col("sku", "text", default="'n/a'")]))
    result = compute_diff(b, c)
    col_entries = [e for e in result.entries if e.name == "sku"]
    # Both the type change and default change must surface
    details = " ".join(e.detail for e in col_entries)
    assert "type changed" in details
    assert "default" in details


def test_column_nullable_and_default_both_changed():
    """Nullability tightening and default change together both emit."""
    b = _snap(_table("t", [_col("flag", "boolean", nullable=True, default=None)]))
    c = _snap(_table("t", [_col("flag", "boolean", nullable=False, default="false")]))
    result = compute_diff(b, c)
    col_entries = [e for e in result.entries if e.name == "flag"]
    assert len(col_entries) == 2
    details = " ".join(e.detail for e in col_entries)
    assert "NOT NULL" in details
    assert "default changed" in details


# ---------------------------------------------------------------------------
# Unit tests — char_max_length narrowing/widening (Bug 2)
# ---------------------------------------------------------------------------


def test_varchar_narrowed_is_breaking():
    """Reducing varchar length is BREAKING — can truncate existing data."""
    b = _snap(_table("users", [_col("email", "character varying", char_max_length=255)]))
    c = _snap(_table("users", [_col("email", "character varying", char_max_length=50)]))
    result = compute_diff(b, c)
    breaking = result.breaking
    assert len(breaking) == 1
    assert "narrowed" in breaking[0].detail
    assert "255" in breaking[0].detail
    assert "50" in breaking[0].detail


def test_varchar_widened_is_additive():
    """Increasing varchar length is ADDITIVE — always safe."""
    b = _snap(_table("users", [_col("email", "character varying", char_max_length=50)]))
    c = _snap(_table("users", [_col("email", "character varying", char_max_length=255)]))
    result = compute_diff(b, c)
    assert result.breaking == []
    assert len(result.additive) == 1
    assert "widened" in result.additive[0].detail


def test_varchar_same_length_no_diff():
    """Same varchar length should produce no diff."""
    b = _snap(_table("users", [_col("email", "character varying", char_max_length=255)]))
    c = _snap(_table("users", [_col("email", "character varying", char_max_length=255)]))
    result = compute_diff(b, c)
    assert result.entries == []


def test_varchar_null_max_length_no_diff():
    """TEXT type has no max length — both None should not diff."""
    b = _snap(_table("users", [_col("bio", "text", char_max_length=None)]))
    c = _snap(_table("users", [_col("bio", "text", char_max_length=None)]))
    result = compute_diff(b, c)
    assert result.entries == []


# ---------------------------------------------------------------------------
# Unit tests — index definition changes (Bug 3)
# ---------------------------------------------------------------------------


def test_index_lost_unique_is_breaking():
    """Removing UNIQUE from an existing index is BREAKING."""
    b = _snap(
        _table("parts", [_col("sku", "text")], indexes=[_idx("idx_sku", ["sku"], unique=True)])
    )
    c = _snap(
        _table("parts", [_col("sku", "text")], indexes=[_idx("idx_sku", ["sku"], unique=False)])
    )
    result = compute_diff(b, c)
    breaking = result.breaking
    assert len(breaking) == 1
    assert "UNIQUE" in breaking[0].detail or "unique" in breaking[0].detail.lower()


def test_index_gained_unique_is_additive():
    """Adding UNIQUE to an existing index is ADDITIVE (constrains future inserts)."""
    b = _snap(
        _table("parts", [_col("sku", "text")], indexes=[_idx("idx_sku", ["sku"], unique=False)])
    )
    c = _snap(
        _table("parts", [_col("sku", "text")], indexes=[_idx("idx_sku", ["sku"], unique=True)])
    )
    result = compute_diff(b, c)
    assert result.breaking == []
    assert len(result.additive) == 1


def test_index_columns_changed_is_breaking():
    """Changing which columns an index covers with the same name is BREAKING."""
    b = _snap(
        _table("orders", [_col("a", "int"), _col("b", "int")], indexes=[_idx("idx_ab", ["a", "b"])])
    )
    c = _snap(
        _table("orders", [_col("a", "int"), _col("b", "int")], indexes=[_idx("idx_ab", ["a"])])
    )
    result = compute_diff(b, c)
    breaking = result.breaking
    assert len(breaking) == 1
    assert "columns changed" in breaking[0].detail


def test_index_type_changed_is_informational():
    """Changing index type (btree → hash) on same name is INFORMATIONAL."""
    b = _snap(
        _table(
            "lookups",
            [_col("code", "text")],
            indexes=[_idx("idx_code", ["code"], index_type="btree")],
        )
    )
    c = _snap(
        _table(
            "lookups",
            [_col("code", "text")],
            indexes=[_idx("idx_code", ["code"], index_type="hash")],
        )
    )
    result = compute_diff(b, c)
    assert result.breaking == []
    info = result.informational
    assert len(info) == 1
    assert "btree" in info[0].detail
    assert "hash" in info[0].detail


def test_index_identical_definition_no_diff():
    """Same index name with identical definition produces no entries."""
    b = _snap(_table("t", [_col("x", "int")], indexes=[_idx("idx_x", ["x"], unique=True)]))
    c = _snap(_table("t", [_col("x", "int")], indexes=[_idx("idx_x", ["x"], unique=True)]))
    result = compute_diff(b, c)
    assert result.entries == []


# ---------------------------------------------------------------------------
# Unit tests — SCHEMA-LEVEL category
# ---------------------------------------------------------------------------


def test_new_enum_type_is_schema_level():
    b = _snap(_table("t", [_col("id")]), enums={})
    c = _snap(_table("t", [_col("id")]), enums={"priority": ["low", "high"]})
    result = compute_diff(b, c)
    assert any(e.category == "SCHEMA-LEVEL" and e.object_type == "enum" for e in result.entries)


def test_dropped_enum_type_is_schema_level():
    b = _snap(_table("t", [_col("id")]), enums={"old_type": ["x"]})
    c = _snap(_table("t", [_col("id")]), enums={})
    result = compute_diff(b, c)
    assert any(e.category == "SCHEMA-LEVEL" and "dropped" in e.detail for e in result.entries)


# ---------------------------------------------------------------------------
# Summary / no-change cases
# ---------------------------------------------------------------------------


def test_identical_snapshots_produce_no_entries():
    snap = load_snapshot(BASELINE)
    result = compute_diff(snap, snap)
    assert result.entries == []


def test_summary_counts_match_entries():
    baseline = load_snapshot(BASELINE)
    current = load_snapshot(AFTER)
    result = compute_diff(baseline, current)
    s = result.summary()
    assert s["total"] == len(result.entries)
    assert s["breaking"] + s["additive"] + s["informational"] + s["schema_level"] == s["total"]
