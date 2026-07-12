"""
Database connection handling for pgdrift.

Connection strings are redacted before being stored in snapshots —
the password is stripped so snapshot files are safe to commit.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

try:
    import psycopg
    from psycopg import Connection
except ImportError:
    raise SystemExit(
        "psycopg not found. Install with: pip install 'psycopg[binary]'"
    )


def redact_dsn(dsn: str) -> str:
    """Strip the password from a DSN so it's safe to store in a snapshot file.

    Handles both URL-style (postgres://user:pass@host/db) and
    key=value style (host=... password=...) connection strings.
    """
    # URL-style
    if dsn.startswith(("postgres://", "postgresql://")):
        parsed = urlparse(dsn)
        # Strip password from netloc (user:pass@host)
        if parsed.password:
            netloc = parsed.hostname or ""
            if parsed.port:
                netloc = f"{netloc}:{parsed.port}"
            if parsed.username:
                netloc = f"{parsed.username}@{netloc}"
            parsed = parsed._replace(netloc=netloc)
        # Strip password from the query string (?password=... is valid libpq)
        if parsed.query:
            qs = parse_qs(parsed.query, keep_blank_values=True)
            qs.pop("password", None)
            parsed = parsed._replace(query=urlencode(qs, doseq=True))
        return urlunparse(parsed)

    # Key=value style: strip password=... token
    return re.sub(r"password\s*=\s*\S+", "password=***", dsn, flags=re.IGNORECASE)


def get_connection(dsn: str, autocommit: bool = True) -> Connection:
    """Open a psycopg connection. Raises SystemExit with a clean message on failure.

    Pass autocommit=False when the caller needs all queries to run inside a
    single transaction (e.g. a consistent snapshot).
    """
    try:
        return psycopg.connect(dsn, autocommit=autocommit)
    except Exception as exc:
        raise SystemExit(f"Could not connect to Postgres: {exc}") from exc


def get_db_version(conn: Connection) -> str:
    """Return a human-readable Postgres version string."""
    row = conn.execute("SELECT version()").fetchone()
    return row[0] if row else "unknown"
