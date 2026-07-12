"""CLI smoke tests using click's CliRunner.

No live database required — commands that read snapshots run against the
committed fixtures; commands that need a connection are tested only for
their argument/error handling.
"""

import json
import os
from importlib.resources import files

from click.testing import CliRunner

from pgdrift.cli import main


def test_demo_mutation_is_packaged():
    sql = files("pgdrift.demo").joinpath("mutations.sql").read_text(encoding="utf-8")
    assert "ALTER TABLE" in sql
    assert "DROP DEFAULT" in sql
    assert "DROP INDEX" in sql
    assert "CREATE TYPE" in sql


def test_demo_defaults_to_acme_parts_cloud_database():
    result = _run("demo", "--help")
    assert result.exit_code == 0
    assert "localhost:5432/acmeparts" in result.output


FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
BASELINE = os.path.join(FIXTURES, "baseline.json")
AFTER = os.path.join(FIXTURES, "after_migration.json")


def _run(*args: str, env: dict | None = None):
    return CliRunner().invoke(main, list(args), env=env or {})


# ---------------------------------------------------------------------------
# Group / global behavior
# ---------------------------------------------------------------------------


def test_help_lists_all_commands():
    result = _run("--help")
    assert result.exit_code == 0
    for cmd in ("snapshot", "diff", "watch", "report", "demo"):
        assert cmd in result.output


def test_version_flag():
    result = _run("--version")
    assert result.exit_code == 0
    assert "version" in result.output


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def test_report_renders_fixture_snapshot():
    result = _run("report", BASELINE)
    assert result.exit_code == 0
    # Table names from the fixture should appear in the rendered table
    assert "parts" in result.output


def test_report_missing_file_fails():
    result = _run("report", os.path.join(FIXTURES, "nope.json"))
    assert result.exit_code != 0


# ---------------------------------------------------------------------------
# diff
# ---------------------------------------------------------------------------


def test_diff_identical_snapshots_exits_zero():
    result = _run("diff", BASELINE, BASELINE)
    assert result.exit_code == 0


def test_diff_with_breaking_changes_exits_one():
    result = _run("diff", BASELINE, AFTER)
    assert result.exit_code == 1
    assert "BREAKING" in result.output


def test_diff_json_format_is_machine_readable():
    result = _run("diff", "--format", "json", BASELINE, AFTER)
    assert result.exit_code == 1  # breaking changes still set the exit code
    payload = json.loads(result.output)
    assert set(payload) == {
        "baseline_captured_at",
        "current_captured_at",
        "summary",
        "entries",
    }
    assert payload["summary"]["breaking"] >= 1
    assert all({"category", "object_type", "name", "detail"} <= set(e) for e in payload["entries"])


def test_diff_breaking_only_hides_additive():
    result = _run("diff", "--breaking-only", BASELINE, AFTER)
    assert result.exit_code == 1
    assert "BREAKING" in result.output
    # ADDITIVE section suppressed in breaking-only mode
    assert "new column" not in result.output


def test_diff_rejects_unknown_format():
    result = _run("diff", "--format", "xml", BASELINE, AFTER)
    assert result.exit_code == 2


# ---------------------------------------------------------------------------
# snapshot / watch argument handling (no DB)
# ---------------------------------------------------------------------------


def test_snapshot_without_url_or_env_is_usage_error():
    result = _run("snapshot", env={"DATABASE_URL": ""})
    assert result.exit_code == 2
    assert "DATABASE_URL" in result.output


def test_watch_requires_baseline():
    result = _run("watch", "--url", "postgresql://x@localhost/x")
    assert result.exit_code == 2
    assert "baseline" in result.output.lower()
