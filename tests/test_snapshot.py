"""Tests for snapshot serialization, deserialization, and determinism.

No live database required — all tests run against the committed fixture files.
"""

import json
import os
import tempfile

import pytest

from pgdrift.models import FORMAT_VERSION
from pgdrift.snapshot import load_snapshot, save_snapshot, snapshot_to_dict

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
BASELINE = os.path.join(FIXTURES, "baseline.json")
AFTER = os.path.join(FIXTURES, "after_migration.json")


def test_load_baseline():
    snap = load_snapshot(BASELINE)
    assert snap.format_version == FORMAT_VERSION
    assert "public.parts" in snap.tables
    assert "public.suppliers" in snap.tables
    assert "part_status" in snap.enums


def test_load_after_migration():
    snap = load_snapshot(AFTER)
    assert "public.change_orders" in snap.tables
    co = snap.tables["public.change_orders"]
    assert len(co.foreign_keys) == 1
    assert co.foreign_keys[0].references_table == "parts"


def test_baseline_column_count():
    snap = load_snapshot(BASELINE)
    parts = snap.tables["public.parts"]
    assert len(parts.columns) == 5


def test_primary_key_loaded():
    snap = load_snapshot(BASELINE)
    assert snap.tables["public.parts"].primary_key == ["id"]


def test_unique_constraint_loaded():
    snap = load_snapshot(BASELINE)
    uq = snap.tables["public.parts"].unique_constraints
    assert "uq_parts_part_number" in uq
    assert uq["uq_parts_part_number"] == ["part_number"]


def test_check_constraint_loaded():
    snap = load_snapshot(BASELINE)
    ck = snap.tables["public.suppliers"].check_constraints
    assert "ck_suppliers_country_len" in ck


def test_enum_values_loaded():
    snap = load_snapshot(BASELINE)
    assert snap.enums["part_status"] == ["active", "obsolete", "superseded"]


def test_snapshot_round_trip():
    """save then load should produce an equivalent snapshot."""
    snap = load_snapshot(BASELINE)
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
        path = f.name
    try:
        save_snapshot(snap, path)
        snap2 = load_snapshot(path)
        assert snap2.format_version == snap.format_version
        assert snap2.tables.keys() == snap.tables.keys()
        assert snap2.enums == snap.enums
    finally:
        os.unlink(path)


def test_snapshot_to_dict_keys_are_sorted():
    """Table and enum keys must be sorted so git diffs are stable."""
    snap = load_snapshot(AFTER)
    d = snapshot_to_dict(snap)
    table_keys = list(d["tables"].keys())
    assert table_keys == sorted(table_keys)
    enum_keys = list(d["enums"].keys())
    assert enum_keys == sorted(enum_keys)


def test_snapshot_deterministic_bytes():
    """Two save calls on the same snapshot produce identical JSON."""
    snap = load_snapshot(BASELINE)
    with (
        tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f1,
        tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f2,
    ):
        p1, p2 = f1.name, f2.name
    try:
        save_snapshot(snap, p1)
        save_snapshot(snap, p2)
        assert open(p1).read() == open(p2).read()
    finally:
        os.unlink(p1)
        os.unlink(p2)


def test_format_version_guard():
    """load_snapshot raises ValueError on an unsupported format version."""
    snap = load_snapshot(BASELINE)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        d = snapshot_to_dict(snap)
        d["format_version"] = 99
        json.dump(d, f)
        path = f.name
    try:
        with pytest.raises(ValueError, match="format version"):
            load_snapshot(path)
    finally:
        os.unlink(path)


def test_fixture_dsn_has_no_plaintext_password():
    """Connection field in fixture must not contain anything that looks like a password."""
    snap = load_snapshot(BASELINE)
    # Should not have user:pass@ form
    assert ":/" not in snap.connection.replace("://", "")  # strips the scheme's ://
    # More precisely: if @ present, the part before @ should have no colon (no password)
    if "@" in snap.connection:
        userinfo = snap.connection.split("@")[0].split("://")[-1]
        assert ":" not in userinfo, f"Password visible in connection DSN: {snap.connection}"


def test_redact_dsn_url_with_password():
    """Password in netloc should be stripped."""
    from pgdrift.connect import redact_dsn

    result = redact_dsn("postgresql://pgdrift:s3cr3t@localhost:5432/mydb")
    assert "s3cr3t" not in result
    assert "pgdrift@" in result  # username preserved


def test_redact_dsn_key_value_style():
    from pgdrift.connect import redact_dsn

    result = redact_dsn("host=localhost dbname=mydb password=hunter2 user=pgdrift")
    assert "hunter2" not in result
    assert "password=***" in result


def test_redact_dsn_query_param():
    """Query-string ?password= form must also be stripped."""
    from pgdrift.connect import redact_dsn

    result = redact_dsn("postgresql://pgdrift@localhost/mydb?password=secret")
    assert "secret" not in result


def test_redact_dsn_no_password_unchanged():
    from pgdrift.connect import redact_dsn

    dsn = "postgresql://pgdrift@localhost/mydb"
    assert redact_dsn(dsn) == dsn


def test_snapshot_excludes_system_schemas():
    """Snapshot table list must not include pg_catalog or information_schema tables."""
    # We can test this against the fixture — both fixtures use 'public' schema only
    snap = load_snapshot(BASELINE)
    for key in snap.tables:
        schema = snap.tables[key].schema
        assert schema not in ("pg_catalog", "information_schema", "pg_toast"), (
            f"System table {key} should not appear in snapshot"
        )


def test_not_null_pseudocheck_not_in_fixture():
    """System-generated NOT NULL check constraints should be absent from snapshots.

    These have names like '2200_16418_2_not_null' and vary across clusters.
    """
    snap = load_snapshot(BASELINE)
    for table in snap.tables.values():
        for name in table.check_constraints:
            assert not name.endswith("_not_null") or not name.split("_")[0].isdigit(), (
                f"Auto-generated NOT NULL pseudo-check {name!r} leaked into snapshot"
            )
