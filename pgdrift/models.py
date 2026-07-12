"""
Core data models for pgdrift snapshots and diffs.

All models use plain dataclasses — no ORM, no external schema library.
Keeping it simple so the code is easy to audit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

FORMAT_VERSION = 1


@dataclass
class ColumnSchema:
    name: str
    data_type: str
    nullable: bool
    default: str | None
    char_max_length: int | None = None


@dataclass
class ForeignKey:
    constraint_name: str
    column: str
    references_table: str
    references_column: str
    on_delete: str


@dataclass
class Index:
    index_name: str
    columns: list[str]
    unique: bool
    index_type: str  # btree, hash, gin, gist, etc.


@dataclass
class TableSchema:
    schema: str
    name: str
    columns: list[ColumnSchema] = field(default_factory=list)
    primary_key: list[str] = field(default_factory=list)
    unique_constraints: dict[str, list[str]] = field(default_factory=dict)
    check_constraints: dict[str, str] = field(default_factory=dict)
    foreign_keys: list[ForeignKey] = field(default_factory=list)
    indexes: list[Index] = field(default_factory=list)

    @property
    def qualified_name(self) -> str:
        return f"{self.schema}.{self.name}"

    def column_map(self) -> dict[str, ColumnSchema]:
        return {c.name: c for c in self.columns}


@dataclass
class SnapshotModel:
    format_version: int
    captured_at: str
    db_version: str
    connection: str  # redacted DSN — password stripped before storage
    tables: dict[str, TableSchema] = field(default_factory=dict)
    enums: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class DiffEntry:
    category: str   # BREAKING | ADDITIVE | INFORMATIONAL | SCHEMA-LEVEL
    object_type: str  # table | column | constraint | index | enum
    table: str | None
    name: str
    detail: str

    def __str__(self) -> str:
        loc = f"{self.table}." if self.table else ""
        return f"[{self.category}] {self.object_type} {loc}{self.name}: {self.detail}"


@dataclass
class DiffResult:
    baseline_captured_at: str
    current_captured_at: str
    entries: list[DiffEntry] = field(default_factory=list)

    @property
    def breaking(self) -> list[DiffEntry]:
        return [e for e in self.entries if e.category == "BREAKING"]

    @property
    def additive(self) -> list[DiffEntry]:
        return [e for e in self.entries if e.category == "ADDITIVE"]

    @property
    def informational(self) -> list[DiffEntry]:
        return [e for e in self.entries if e.category == "INFORMATIONAL"]

    @property
    def schema_level(self) -> list[DiffEntry]:
        return [e for e in self.entries if e.category == "SCHEMA-LEVEL"]

    def has_breaking(self) -> bool:
        return len(self.breaking) > 0

    def summary(self) -> dict[str, int]:
        return {
            "breaking": len(self.breaking),
            "additive": len(self.additive),
            "informational": len(self.informational),
            "schema_level": len(self.schema_level),
            "total": len(self.entries),
        }
