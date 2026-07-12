"""
Rich terminal rendering for pgdrift output.

Keeps all display logic here so cli.py stays thin and report
output can be tested by capturing console output.
"""

from __future__ import annotations

import json

from rich.console import Console
from rich.table import Table
from rich import box
from rich.text import Text

from pgdrift.models import DiffResult, SnapshotModel

CATEGORY_STYLES = {
    "BREAKING":     ("red",           "✖"),
    "ADDITIVE":     ("green",         "✚"),
    "INFORMATIONAL":("yellow",        "●"),
    "SCHEMA-LEVEL": ("bright_blue",   "◈"),
}


def print_snapshot_report(snap: SnapshotModel, console: Console | None = None) -> None:
    """Render a snapshot as a rich table — one row per column, grouped by table."""
    con = console or Console()

    con.print(f"\n[bold]Schema snapshot[/bold]  •  captured {snap.captured_at}")
    con.print(f"[dim]{snap.db_version}[/dim]")
    con.print(f"[dim]{snap.connection}[/dim]\n")

    for qualified, ts in sorted(snap.tables.items()):
        tbl = Table(
            title=f"[bold]{qualified}[/bold]",
            box=box.SIMPLE_HEAD,
            show_header=True,
            header_style="bold cyan",
            expand=False,
        )
        tbl.add_column("column", style="white")
        tbl.add_column("type", style="dim")
        tbl.add_column("nullable", justify="center")
        tbl.add_column("default", style="dim")

        for col in ts.columns:
            tbl.add_row(
                col.name,
                col.data_type,
                "yes" if col.nullable else "[bold]no[/bold]",
                col.default or "",
            )
        con.print(tbl)

        if ts.primary_key:
            con.print(f"  [dim]PK:[/dim] {', '.join(ts.primary_key)}")
        if ts.unique_constraints:
            for name, cols in ts.unique_constraints.items():
                con.print(f"  [dim]UNIQUE {name}:[/dim] {', '.join(cols)}")
        if ts.indexes:
            for ix in ts.indexes:
                u = "UNIQUE " if ix.unique else ""
                con.print(f"  [dim]INDEX {ix.index_name}:[/dim] {u}{', '.join(ix.columns)} ({ix.index_type})")
        con.print()

    if snap.enums:
        con.print("[bold]Enums[/bold]")
        for name, vals in sorted(snap.enums.items()):
            con.print(f"  [cyan]{name}[/cyan]: {', '.join(vals)}")
        con.print()


def print_diff_report(result: DiffResult, console: Console | None = None, breaking_only: bool = False) -> None:
    """Render a DiffResult as a rich categorized report."""
    con = console or Console()
    s = result.summary()

    # Summary line
    parts = []
    if s["breaking"]:
        parts.append(f"[bold red]{s['breaking']} BREAKING[/bold red]")
    if s["additive"]:
        parts.append(f"[bold green]{s['additive']} additive[/bold green]")
    if s["informational"]:
        parts.append(f"[yellow]{s['informational']} informational[/yellow]")
    if s["schema_level"]:
        parts.append(f"[bright_blue]{s['schema_level']} schema-level[/bright_blue]")

    if not parts:
        con.print("\n[bold green]✔ No schema changes detected.[/bold green]\n")
        return

    con.print(f"\n[bold]Schema drift detected[/bold]  •  {' · '.join(parts)}")
    con.print(f"[dim]baseline: {result.baseline_captured_at}[/dim]")
    con.print(f"[dim]current:  {result.current_captured_at}[/dim]\n")

    categories = ["BREAKING", "ADDITIVE", "INFORMATIONAL", "SCHEMA-LEVEL"]
    if breaking_only:
        categories = ["BREAKING"]

    for cat in categories:
        entries = [e for e in result.entries if e.category == cat]
        if not entries:
            continue
        style, icon = CATEGORY_STYLES[cat]
        con.print(f"[bold {style}]{icon} {cat}[/bold {style}]")
        for e in entries:
            loc = f"[dim]{e.table}.[/dim]" if e.table else ""
            con.print(f"  {loc}[bold]{e.name}[/bold]  [dim]{e.detail}[/dim]")
        con.print()


def diff_to_json(result: DiffResult) -> str:
    """Serialize a DiffResult to a JSON string suitable for CI consumption."""
    from dataclasses import asdict
    return json.dumps(
        {
            "baseline_captured_at": result.baseline_captured_at,
            "current_captured_at": result.current_captured_at,
            "summary": result.summary(),
            "entries": [asdict(e) for e in result.entries],
        },
        indent=2,
    )
