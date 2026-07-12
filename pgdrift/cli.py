"""
pgdrift CLI — entry point for all commands.

Commands:
  snapshot  Capture the current schema to a JSON file.
  diff      Compare two snapshot files and report changes.
  watch     Poll a database for drift against a baseline.
  report    Pretty-print a snapshot as a table.
  demo      Run a demo against acme-parts-cloud on localhost.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

import click
from rich.console import Console

from pgdrift.diff import compute_diff
from pgdrift.report import diff_to_json, print_diff_report, print_snapshot_report
from pgdrift.snapshot import load_snapshot, save_snapshot, take_snapshot

console = Console()


def _resolve_dsn(dsn: str | None) -> str:
    """Return the DSN from argument or DATABASE_URL env var."""
    value = dsn or os.environ.get("DATABASE_URL")
    if not value:
        raise click.UsageError(
            "No connection string provided. "
            "Pass --url or set DATABASE_URL environment variable."
        )
    return value


@click.group()
@click.version_option(package_name="pgdrift")
def main() -> None:
    """pgdrift — Postgres schema snapshot and drift detector."""


@main.command()
@click.option("--url", envvar="DATABASE_URL", help="Postgres connection string.")
@click.option("--out", default="snapshots", show_default=True, help="Directory to write snapshot into.")
@click.option("--label", default=None, help="Optional label included in the output filename.")
def snapshot(url: str | None, out: str, label: str | None) -> None:
    """Capture the current schema to a JSON snapshot file."""
    dsn = _resolve_dsn(url)
    console.print("[dim]Connecting...[/dim]")
    snap = take_snapshot(dsn)

    os.makedirs(out, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    suffix = f"_{label}" if label else ""
    filename = os.path.join(out, f"snapshot_{ts}{suffix}.json")

    save_snapshot(snap, filename)
    n_tables = len(snap.tables)
    n_enums = len(snap.enums)
    console.print(f"[green]✔[/green] Snapshot saved: [bold]{filename}[/bold]")
    console.print(f"  {n_tables} tables · {n_enums} enum types")


@main.command()
@click.argument("baseline_file")
@click.argument("current_file")
@click.option("--format", "fmt", default="text", type=click.Choice(["text", "json"]), show_default=True)
@click.option("--breaking-only", is_flag=True, default=False, help="Show only BREAKING changes.")
def diff(baseline_file: str, current_file: str, fmt: str, breaking_only: bool) -> None:
    """Compare two snapshot files and show what changed.

    Exit code 1 if any BREAKING changes are present.
    """
    baseline = load_snapshot(baseline_file)
    current = load_snapshot(current_file)
    result = compute_diff(baseline, current)

    if fmt == "json":
        click.echo(diff_to_json(result))
    else:
        print_diff_report(result, console=console, breaking_only=breaking_only)

    if result.has_breaking():
        sys.exit(1)


@main.command()
@click.argument("snapshot_file")
def report(snapshot_file: str) -> None:
    """Pretty-print a snapshot as a rich table."""
    snap = load_snapshot(snapshot_file)
    print_snapshot_report(snap, console=console)


@main.command()
@click.option("--url", envvar="DATABASE_URL", help="Postgres connection string.")
@click.option("--baseline", required=True, help="Path to baseline snapshot JSON.")
@click.option("--interval", default=30, show_default=True, help="Poll interval in seconds.")
@click.option("--out", "alert_log", default=None, help="Append BREAKING alerts to this file.")
def watch(url: str | None, baseline: str, interval: int, alert_log: str | None) -> None:
    """Poll a database for schema drift against a baseline.

    Exits with code 1 immediately if any BREAKING change is detected.
    """
    from pgdrift.watch import watch as _watch
    dsn = _resolve_dsn(url)
    _watch(dsn, baseline, interval=interval, alert_log=alert_log, console=console)


@main.command()
@click.option("--url", default="postgresql://acme:acme@localhost:5432/acme", show_default=True)
def demo(url: str) -> None:
    """Run a demo diff against acme-parts-cloud on localhost.

    Requires acme-parts-cloud running: docker compose up -d
    """
    import tempfile

    console.print("[bold]pgdrift demo[/bold]  →  acme-parts-cloud\n")

    # Baseline snapshot
    console.print("[dim]Taking baseline snapshot...[/dim]")
    try:
        snap_a = take_snapshot(url)
    except SystemExit:
        console.print(
            "[red]Could not connect.[/red] "
            "Is acme-parts-cloud running? Try: docker compose up -d"
        )
        sys.exit(1)

    console.print(f"[green]✔[/green] Baseline: {len(snap_a.tables)} tables, {len(snap_a.enums)} enums\n")
    print_snapshot_report(snap_a, console=console)

    # Apply demo mutation
    demo_sql = os.path.join(os.path.dirname(__file__), "..", "demo", "mutations.sql")
    if os.path.exists(demo_sql):
        console.print("[dim]Applying demo schema mutation (demo/mutations.sql)...[/dim]")
        from pgdrift.connect import get_connection
        conn = get_connection(url)
        conn.execute(open(demo_sql).read())
        conn.close()
        console.print("[green]✔[/green] Mutation applied.\n")
    else:
        console.print("[yellow]demo/mutations.sql not found — skipping mutation step.[/yellow]\n")
        console.print("Take a second snapshot manually and run: pgdrift diff <baseline> <current>\n")
        return

    # Post-mutation snapshot
    console.print("[dim]Taking post-mutation snapshot...[/dim]")
    snap_b = take_snapshot(url)
    result = compute_diff(snap_a, snap_b)

    console.print("\n[bold]Diff result:[/bold]")
    print_diff_report(result, console=console)
