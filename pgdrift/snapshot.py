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
from datetime import datetime, timezone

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
          AND table_schema NOT IN %(exclude)s
        ORDER BY table_schema, table_name
        """,
        {"exclude": tuple(EXCLUDE_SCHEMAS)},
    ).fetchall()
    return rows


def _fetch_columns(conn, schema: str, table: str) -> list[ColumnSchema]:
    """Fetch columns for a single table, sorted by ordinal position."""
    rows = conn.execute(
        """
        SELECT column_name,
               data_type,
               is_nullable,
               column_default,
               character_maximum_length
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
