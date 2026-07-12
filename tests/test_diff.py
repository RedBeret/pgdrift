"""Tests for the diff classification engine.

One test per change category + per change type. Fixtures drive the happy-path
integration test; unit tests use minimal hand-crafted SnapshotModels so
failures are easy to diagnose.
"""

import os

import pytest

from pgdrift.diff import compute_diff
from pgdrift.models import (
    ColumnSchema,
    DiffResult,
    ForeignKey,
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


def _col(name: str, dtype: str = "integer", nullable: bool = True, default: str | None = None) -> ColumnSchema:
    return ColumnSchema(name=name, data_type=dtype, nullable=nullable, default=default)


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

    additive_cols = [e for e in result.additive if e.object_type == "column" and e.name == "weight_kg"]
    assert len(additive_cols) == 1


def test_fixture_diff_new_table_is_additive():
    baseline = load_snapshot(BASELINE)
    current = load_snapshot(AFTER)
    result = compute_diff(baseline, current)

    new_tables = [e for e in result.additive if e.object_type == "table" and "change_orders" in e.name]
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

def test_not_null_to_nullable_is_informational():
    b = _snap(_table("t", [_col("code", nullable=False)]))
    c = _snap(_table("t", [_col("code", nullable=True)]))
    result = compute_diff(b, c)
    assert any(e.category == "INFORMATIONAL" and "relaxed" in e.detail for e in result.entries)


def test_default_change_is_informational():
    b = _snap(_table("t", [_col("priority", default="1")]))
    c = _snap(_table("t", [_col("priority", default="5")]))
    result = compute_diff(b, c)
    assert any(e.category == "INFORMATIONAL" and "default changed" in e.detail for e in result.entries)


def test_dropped_index_is_informational():
    idx = Index(index_name="idx_old", unique=False, index_type="btree", columns=["col"])
    b = _snap(_table("t", [_col("id"), _col("col")], indexes=[idx]))
    c = _snap(_table("t", [_col("id"), _col("col")]))
    result = compute_diff(b, c)
    assert any(e.category == "INFORMATIONAL" and e.object_type == "index" for e in result.entries)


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
