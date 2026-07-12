"""Tests for watch mode.

take_snapshot is monkeypatched so no live database is needed; time.sleep
is patched out so polling sequences run instantly.
"""

import io
import os

import pytest
from rich.console import Console

from pgdrift import watch as watch_mod
from pgdrift.snapshot import load_snapshot

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
BASELINE = os.path.join(FIXTURES, "baseline.json")
AFTER = os.path.join(FIXTURES, "after_migration.json")

DSN = "postgresql://test@localhost/test"


def _console() -> Console:
    return Console(file=io.StringIO(), width=120)


def _no_sleep(monkeypatch):
    monkeypatch.setattr(watch_mod.time, "sleep", lambda _s: None)


def test_watch_exits_one_on_breaking_drift(monkeypatch):
    """First poll returns a snapshot with BREAKING drift → exit code 1."""
    _no_sleep(monkeypatch)
    drifted = load_snapshot(AFTER)
    monkeypatch.setattr(watch_mod, "take_snapshot", lambda _dsn: drifted)

    with pytest.raises(SystemExit) as excinfo:
        watch_mod.watch(DSN, BASELINE, interval=0, console=_console())
    assert excinfo.value.code == 1


def test_watch_writes_alert_log_on_breaking(monkeypatch, tmp_path):
    """BREAKING drift appends a timestamped alert line to --out file."""
    _no_sleep(monkeypatch)
    drifted = load_snapshot(AFTER)
    monkeypatch.setattr(watch_mod, "take_snapshot", lambda _dsn: drifted)
    log = tmp_path / "alerts.log"

    with pytest.raises(SystemExit):
        watch_mod.watch(DSN, BASELINE, interval=0, alert_log=str(log), console=_console())

    content = log.read_text()
    assert "BREAKING drift detected" in content
    assert content.strip().startswith("[")  # timestamped


def test_watch_keeps_polling_when_no_drift(monkeypatch):
    """Unchanged snapshots poll quietly; a later breaking poll still exits 1."""
    _no_sleep(monkeypatch)
    clean = load_snapshot(BASELINE)
    drifted = load_snapshot(AFTER)
    polls = iter([clean, clean, clean, drifted])
    monkeypatch.setattr(watch_mod, "take_snapshot", lambda _dsn: next(polls))

    with pytest.raises(SystemExit) as excinfo:
        watch_mod.watch(DSN, BASELINE, interval=0, console=_console())
    assert excinfo.value.code == 1


def test_watch_ctrl_c_exits_zero(monkeypatch):
    """KeyboardInterrupt (Ctrl-C) is a clean stop — exit code 0."""
    _no_sleep(monkeypatch)

    def _interrupt(_dsn):
        raise KeyboardInterrupt

    monkeypatch.setattr(watch_mod, "take_snapshot", _interrupt)

    with pytest.raises(SystemExit) as excinfo:
        watch_mod.watch(DSN, BASELINE, interval=0, console=_console())
    assert excinfo.value.code == 0
