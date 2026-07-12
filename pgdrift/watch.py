"""
Watch mode for pgdrift — poll a database for schema drift on an interval.

Exits non-zero if any BREAKING change is detected, so it can be used
as a background process during migrations or blue-green deploys.
"""

from __future__ import annotations

import sys
import time
from datetime import UTC, datetime

from rich.console import Console

from pgdrift.diff import compute_diff
from pgdrift.report import print_diff_report
from pgdrift.snapshot import load_snapshot, take_snapshot


def watch(
    dsn: str,
    baseline_path: str,
    interval: int = 30,
    alert_log: str | None = None,
    console: Console | None = None,
) -> None:
    """Poll for drift against a baseline snapshot.

    Prints a diff report each time drift is detected. Exits with code 1
    if any BREAKING change appears. Runs indefinitely until interrupted
    (Ctrl-C) if no breaking changes occur.

    Args:
        dsn: Postgres connection string.
        baseline_path: Path to the baseline snapshot JSON.
        interval: Seconds between polls. Default 30.
        alert_log: If set, append BREAKING alerts to this file.
        console: Rich Console instance (defaults to stderr for watch output).
    """
    con = console or Console(stderr=True)
    baseline = load_snapshot(baseline_path)

    con.print(f"[bold]pgdrift watch[/bold]  polling every {interval}s")
    con.print(f"[dim]baseline: {baseline.captured_at}[/dim]")
    con.print("[dim]Press Ctrl-C to stop.[/dim]\n")

    try:
        while True:
            current = take_snapshot(dsn)
            result = compute_diff(baseline, current)

            if result.entries:
                ts = datetime.now(UTC).isoformat(timespec="seconds")
                con.print(f"[dim]{ts}[/dim] drift detected:")
                print_diff_report(result, console=con)

                if result.has_breaking():
                    msg = f"[{ts}] BREAKING drift detected — {result.summary()['breaking']} breaking change(s)\n"
                    if alert_log:
                        with open(alert_log, "a", encoding="utf-8") as f:
                            f.write(msg)
                    con.print(
                        "[bold red]Exiting with code 1 — BREAKING changes detected.[/bold red]"
                    )
                    sys.exit(1)
            else:
                ts = datetime.now(UTC).isoformat(timespec="seconds")
                con.print(f"[dim]{ts}  no changes[/dim]")

            time.sleep(interval)

    except KeyboardInterrupt:
        con.print("\n[dim]watch stopped.[/dim]")
        sys.exit(0)
