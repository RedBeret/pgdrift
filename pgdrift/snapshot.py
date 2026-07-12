"""
Schema snapshot logic for pgdrift.

Reads from information_schema and pg_catalog. No ORM — plain SQL so
the queries are easy to read and the dependency footprint stays small.

Snapshot output is deterministically sorted (schema → table → column →
constraint name) so a git diff on two snapshot files is meaningful.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime

from pgdrift.connect import get_connection, get_db_version, redact_dsn
from pgdrift.models import (
    FORMAT_VERSION,
    ColumnSchema,
    ForeignKey,
    Index,
    SnapshotModel,
    TableSchema,
)

# Tables in these schemas are almost never interesting to drift-detect
EXCLUDE_SCHEMAS = frozenset({"pg_catalog", "information_schema", "pg_toast"})


def _fetch_tables(conn) -> list[tuple[str, str]]:
    """Return (schema, table_name) for all user tables, sorted."""
    rows = conn.execute(
        """
        SELECT table_schema, table_name
        FROM information_schema.tables
        WHERE table_type = 'BASE TABLE'
          AND table_schema != ALL(%s)
        ORDER BY table_schema, table_name
        """,
        (list(EXCLUDE_SCHEMAS),),
    ).fetchall()
    return rows


def _fetch_columns(conn, schema: str, table: str) -> list[ColumnSchema]:
    """Fetch columns for a single table, sorted by ordinal position."""
    rows = conn.execute(
        """
        SELECT column_name, data_type, is_nullable,
               column_default, character_maximum_length
        FROM information_schema.columns
        WHERE table_schema = %s AND table_name = %s
        ORDER BY ordinal_position
        """,
        (schema, table),
    ).fetchall()
    return [
        ColumnSchema(
            name=r[0],
            data_type=r[1],
            nullable=(r[2] == "YES"),
            default=r[3],
            char_max_length=r[4],
        )
        for r in rows
    ]


def _fetch_primary_key(conn, schema: str, table: str) -> list[str]:
    """Return PK columns in key-ordinal order."""
    rows = conn.execute(
        """
        SELECT kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema    = kcu.table_schema
         AND tc.table_name      = kcu.table_name
        WHERE tc.constraint_type = 'PRIMARY KEY'
          AND tc.table_schema = %s AND tc.table_name = %s
        ORDER BY kcu.ordinal_position
        """,
        (schema, table),
    ).fetchall()
    return [r[0] for r in rows]


def _fetch_unique_constraints(conn, schema: str, table: str) -> dict[str, list[str]]:
    """Return {constraint_name: [columns]} for UNIQUE constraints (not PK)."""
    rows = conn.execute(
        """
        SELECT tc.constraint_name, kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema    = kcu.table_schema
         AND tc.table_name      = kcu.table_name
        WHERE tc.constraint_type = 'UNIQUE'
          AND tc.table_schema = %s AND tc.table_name = %s
        ORDER BY tc.constraint_name, kcu.ordinal_position
        """,
        (schema, table),
    ).fetchall()
    result: dict[str, list[str]] = {}
    for name, col in rows:
        result.setdefault(name, []).append(col)
    return dict(sorted(result.items()))


def _fetch_check_constraints(conn, schema: str, table: str) -> dict[str, str]:
    """Return {constraint_name: check_clause} for CHECK constraints."""
    rows = conn.execute(
        """
        SELECT cc.constraint_name, cc.check_clause
        FROM information_schema.check_constraints cc
        JOIN information_schema.table_constraints tc
          ON cc.constraint_name   = tc.constraint_name
         AND cc.constraint_schema = tc.table_schema
        WHERE tc.table_schema = %s AND tc.table_name = %s
          AND tc.constraint_type = 'CHECK'
          -- Exclude system-generated NOT NULL pseudo-checks (e.g.
          -- '2200_16418_2_not_null'): their OID-derived names change across
          -- dump/restore cycles and would produce phantom drift.
          AND cc.constraint_name NOT LIKE '%%\\_not\\_null'
        ORDER BY cc.constraint_name
        """,
        (schema, table),
    ).fetchall()
    return {r[0]: r[1] for r in rows}


def _fetch_foreign_keys(conn, schema: str, table: str) -> list[ForeignKey]:
    """Return all FK constraints on this table."""
    rows = conn.execute(
        """
        SELECT tc.constraint_name, kcu.column_name,
               ccu.table_name AS ref_table, ccu.column_name AS ref_column,
               rc.delete_rule
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema    = kcu.table_schema
         AND tc.table_name      = kcu.table_name
        JOIN information_schema.referential_constraints rc
          ON tc.constraint_name  = rc.constraint_name
         AND tc.table_schema     = rc.constraint_schema
        JOIN information_schema.constraint_column_usage ccu
          ON rc.unique_constraint_name   = ccu.constraint_name
         AND rc.unique_constraint_schema = ccu.constraint_schema
        WHERE tc.constraint_type = 'FOREIGN KEY'
          AND tc.table_schema = %s AND tc.table_name = %s
        ORDER BY tc.constraint_name, kcu.ordinal_position
        """,
        (schema, table),
    ).fetchall()
    return [
        ForeignKey(
            constraint_name=r[0],
            column=r[1],
            references_table=r[2],
            references_column=r[3],
            on_delete=r[4],
        )
        for r in rows
    ]


def _fetch_indexes(conn, schema: str, table: str) -> list[Index]:
    """Return non-PK indexes using pg_catalog (information_schema doesn't expose index type)."""
    rows = conn.execute(
        """
        SELECT i.relname, ix.indisunique, am.amname,
               array_agg(a.attname ORDER BY k.ordinality) AS columns
        FROM pg_index ix
        JOIN pg_class t  ON t.oid  = ix.indrelid
        JOIN pg_class i  ON i.oid  = ix.indexrelid
        JOIN pg_am    am ON am.oid = i.relam
        JOIN pg_namespace ns ON ns.oid = t.relnamespace
        JOIN LATERAL unnest(ix.indkey) WITH ORDINALITY AS k(attnum, ordinality) ON true
        JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.attnum
        WHERE ns.nspname = %s AND t.relname = %s AND NOT ix.indisprimary
        GROUP BY i.relname, ix.indisunique, am.amname
        ORDER BY i.relname
        """,
        (schema, table),
    ).fetchall()
    return [Index(index_name=r[0], unique=r[1], index_type=r[2], columns=list(r[3])) for r in rows]


def _fetch_enums(conn) -> dict[str, list[str]]:
    """Return {enum_name: [values]} for all user-defined enum types."""
    rows = conn.execute(
        """
        SELECT t.typname, e.enumlabel
        FROM pg_type t
        JOIN pg_enum e ON e.enumtypid = t.oid
        JOIN pg_namespace ns ON ns.oid = t.typnamespace
        WHERE ns.nspname != ALL(%s)
        ORDER BY t.typname, e.enumsortorder
        """,
        (list(EXCLUDE_SCHEMAS),),
    ).fetchall()
    result: dict[str, list[str]] = {}
    for name, label in rows:
        result.setdefault(name, []).append(label)
    return dict(sorted(result.items()))


def take_snapshot(dsn: str) -> SnapshotModel:
    """Connect and return a full SnapshotModel of the current schema."""
    # autocommit=False: every query below runs inside one transaction, so a
    # migration running concurrently cannot produce a torn snapshot (e.g. a
    # table present in the table list but with post-ALTER columns).
    conn = get_connection(dsn, autocommit=False)
    # Must be the first statement of the transaction.
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    db_version = get_db_version(conn)
    captured_at = datetime.now(UTC).isoformat()

    tables: dict[str, TableSchema] = {}
    for schema, name in _fetch_tables(conn):
        ts = TableSchema(
            schema=schema,
            name=name,
            columns=_fetch_columns(conn, schema, name),
            primary_key=_fetch_primary_key(conn, schema, name),
            unique_constraints=_fetch_unique_constraints(conn, schema, name),
            check_constraints=_fetch_check_constraints(conn, schema, name),
            foreign_keys=_fetch_foreign_keys(conn, schema, name),
            indexes=_fetch_indexes(conn, schema, name),
        )
        tables[ts.qualified_name] = ts

    enums = _fetch_enums(conn)
    conn.commit()
    conn.close()

    return SnapshotModel(
        format_version=FORMAT_VERSION,
        captured_at=captured_at,
        db_version=db_version,
        connection=redact_dsn(dsn),
        tables=tables,
        enums=enums,
    )


def snapshot_to_dict(snap: SnapshotModel) -> dict:
    """Convert to a JSON-serializable dict with deterministically sorted keys."""
    d = asdict(snap)
    d["tables"] = dict(sorted(d["tables"].items()))
    d["enums"] = dict(sorted(d["enums"].items()))
    return d


def save_snapshot(snap: SnapshotModel, path: str) -> None:
    """Write a snapshot to a JSON file."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(snapshot_to_dict(snap), f, indent=2, default=str)
        f.write("\n")


def load_snapshot(path: str) -> SnapshotModel:
    """Load and reconstruct a SnapshotModel from a JSON file."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    version = data.get("format_version", 0)
    if version != FORMAT_VERSION:
        raise ValueError(
            f"Snapshot format version {version} not supported "
            f"(expected {FORMAT_VERSION}). Re-run pgdrift snapshot."
        )
    tables = {}
    for key, t in data["tables"].items():
        ts = TableSchema(
            schema=t["schema"],
            name=t["name"],
            columns=[ColumnSchema(**c) for c in t["columns"]],
            primary_key=t["primary_key"],
            unique_constraints=t["unique_constraints"],
            check_constraints=t["check_constraints"],
            foreign_keys=[ForeignKey(**fk) for fk in t["foreign_keys"]],
            indexes=[Index(**ix) for ix in t["indexes"]],
        )
        tables[key] = ts
    return SnapshotModel(
        format_version=data["format_version"],
        captured_at=data["captured_at"],
        db_version=data["db_version"],
        connection=data["connection"],
        tables=tables,
        enums=data["enums"],
    )
