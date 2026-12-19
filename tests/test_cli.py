import json
import sqlite3
import sys

import pytest

from jobos.cli import main


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["jobos", *args])
    main()


def test_show_details_and_history(monkeypatch, capsys, tmp_path):
    db = str(tmp_path / "jobos #1 100%.sqlite3")
    run(monkeypatch, "add", db, "--company", "Example Co", "--role", "Engineer",
        "--source", "Referral", "--notes", "Synthetic note")
    created = json.loads(capsys.readouterr().out)
    app_id = str(created["id"])
    assert "notes" not in created
    run(monkeypatch, "move", db, app_id, "applied", "--version", "1", "--today", "2030-01-01")
    capsys.readouterr()
    run(monkeypatch, "plan", db, app_id, "--version", "2", "--action", "Prepare notes",
        "--due", "2030-01-02")
    capsys.readouterr()

    run(monkeypatch, "show", db, app_id)
    details = json.loads(capsys.readouterr().out)
    assert details["source"] == "Referral"
    assert details["notes"] == "Synthetic note"
    assert details["stage"] == "applied"
    assert details["version"] == 3
    assert details["created_at"] <= details["updated_at"]

    run(monkeypatch, "history", db, app_id)
    events = json.loads(capsys.readouterr().out)
    assert [event["event_type"] for event in events] == [
        "created",
        "stage_changed",
        "next_action_changed",
    ]
    assert (events[1]["from_stage"], events[1]["to_stage"]) == ("saved", "applied")
    assert events[2]["details"] == {"action": "Prepare notes", "due": "2030-01-02"}


@pytest.mark.parametrize("command", ["show", "history"])
def test_unknown_application_has_cli_error(command, monkeypatch, capsys, tmp_path):
    db = str(tmp_path / "jobos.sqlite3")
    run(monkeypatch, "init", db)
    capsys.readouterr()
    with pytest.raises(SystemExit) as exc:
        run(monkeypatch, command, db, "999")
    assert exc.value.code == 2
    assert "application 999 does not exist" in capsys.readouterr().err


def test_stale_plan_has_cli_error_without_changes(monkeypatch, capsys, tmp_path):
    db = str(tmp_path / "jobos.sqlite3")
    run(monkeypatch, "add", db, "--company", "Example Co", "--role", "Engineer")
    app_id = str(json.loads(capsys.readouterr().out)["id"])
    run(monkeypatch, "plan", db, app_id, "--version", "1", "--action", "Original action")
    capsys.readouterr()

    with pytest.raises(SystemExit) as exc:
        run(monkeypatch, "plan", db, app_id, "--version", "1", "--action", "Stale action")
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "application changed; refresh it" in err
    assert "Traceback" not in err

    run(monkeypatch, "show", db, app_id)
    details = json.loads(capsys.readouterr().out)
    assert details["next_action"] == "Original action"
    assert details["version"] == 2


@pytest.mark.parametrize(
    ("command", "args", "current_error"),
    [
        ("move", ("withdrawn",), "cannot move an application from withdrawn to withdrawn"),
        ("plan", ("--action", "Follow up"), "terminal applications cannot have a next action"),
    ],
)
def test_stale_update_precedes_current_stage_rules(
    command, args, current_error, monkeypatch, capsys, tmp_path,
):
    db = str(tmp_path / "jobos.sqlite3")
    run(monkeypatch, "add", db, "--company", "Example Co", "--role", "Engineer")
    created = json.loads(capsys.readouterr().out)
    app_id, original_version = str(created["id"]), str(created["version"])
    run(monkeypatch, "move", db, app_id, "withdrawn", "--version", original_version)
    closed = json.loads(capsys.readouterr().out)

    for version, error in (
        (original_version, "application changed; refresh it"),
        (str(closed["version"]), current_error),
    ):
        with pytest.raises(SystemExit) as exc:
            run(monkeypatch, command, db, app_id, *args, "--version", version)
        assert exc.value.code == 2
        assert error in capsys.readouterr().err

    run(monkeypatch, "show", db, app_id)
    after = json.loads(capsys.readouterr().out)
    assert (after["stage"], after["version"], after["next_action"]) == ("withdrawn", 2, None)
    run(monkeypatch, "history", db, app_id)
    assert [e["event_type"] for e in json.loads(capsys.readouterr().out)] == [
        "created", "stage_changed",
    ]


def test_closing_application_clears_followup_and_keeps_history(monkeypatch, capsys, tmp_path):
    db = str(tmp_path / "jobos.sqlite3")
    run(monkeypatch, "add", db, "--company", "Example Co", "--role", "Engineer")
    app_id = str(json.loads(capsys.readouterr().out)["id"])
    run(
        monkeypatch, "plan", db, app_id, "--version", "1",
        "--action", "Follow up", "--due", "2030-01-02",
    )
    capsys.readouterr()
    run(monkeypatch, "move", db, app_id, "applied", "--version", "2", "--today", "2030-01-01")
    assert json.loads(capsys.readouterr().out)["next_action"] == "Follow up"

    run(monkeypatch, "move", db, app_id, "withdrawn", "--version", "3", "--today", "2030-01-01")
    closed = json.loads(capsys.readouterr().out)
    assert closed["next_action"] is None
    assert closed["next_action_due"] is None
    assert closed["version"] == 4

    run(monkeypatch, "history", db, app_id)
    events = json.loads(capsys.readouterr().out)
    assert len(events) == 4
    assert events[1]["details"] == {"action": "Follow up", "due": "2030-01-02"}
    assert events[-1]["details"] == {"cleared_action": "Follow up", "cleared_due": "2030-01-02"}

    run(monkeypatch, "dashboard", db, "--today", "2030-01-02")
    dashboard = json.loads(capsys.readouterr().out)
    assert dashboard["active_count"] == 0
    assert dashboard["next_actions"] == []


def test_dashboard_text_preserves_queue_and_default_json(monkeypatch, capsys, tmp_path):
    db = str(tmp_path / "jobos.sqlite3")
    run(monkeypatch, "add", db, "--company", "Example Co", "--role", "Engineer")
    app_id = str(json.loads(capsys.readouterr().out)["id"])
    run(
        monkeypatch, "plan", db, app_id, "--version", "1",
        "--action", "Follow up", "--due", "2030-01-02",
    )
    capsys.readouterr()

    run(monkeypatch, "dashboard", db, "--today", "2030-01-03", "--format", "text")
    output = capsys.readouterr().out
    assert "JobOS dashboard | 2030-01-03" in output
    assert "Active applications: 1" in output
    assert "Overdue (1)" in output
    assert "Due today (0)" in output
    assert f"#{app_id} Example Co | Engineer | Follow up (due 2030-01-02)" in output

    run(monkeypatch, "dashboard", db, "--today", "2030-01-03")
    default = json.loads(capsys.readouterr().out)
    assert default["overdue"][0]["id"] == int(app_id)

    run(monkeypatch, "dashboard", db, "--today", "2030-01-03", "--format", "json")
    assert json.loads(capsys.readouterr().out) == default


def test_dashboard_separates_and_orders_dated_followups(monkeypatch, capsys, tmp_path):
    db = str(tmp_path / "jobos.sqlite3")
    for due in ("2030-01-06", "2030-01-01", "2030-01-03", "2030-01-04"):
        run(monkeypatch, "add", db, "--company", "Example Co", "--role", f"Role {due}")
        app_id = str(json.loads(capsys.readouterr().out)["id"])
        run(
            monkeypatch, "plan", db, app_id, "--version", "1",
            "--action", "Follow up", "--due", due,
        )
        capsys.readouterr()

    run(monkeypatch, "dashboard", db, "--today", "2030-01-03")
    output = json.loads(capsys.readouterr().out)
    assert [item["next_action_due"] for item in output["overdue"]] == ["2030-01-01"]
    assert [item["next_action_due"] for item in output["due_today"]] == ["2030-01-03"]
    assert [item["next_action_due"] for item in output["upcoming"]] == [
        "2030-01-04", "2030-01-06",
    ]
    assert len(output["next_actions"]) == 4

    run(monkeypatch, "dashboard", db, "--today", "2030-01-03", "--format", "text")
    assert "Upcoming (2)" in capsys.readouterr().out


def test_dashboard_only_flags_active_applications_without_actions(monkeypatch, capsys, tmp_path):
    db = str(tmp_path / "jobos.sqlite3")
    for company in ("Needs plan", "Has undated plan", "Closed"):
        run(monkeypatch, "add", db, "--company", company, "--role", "Engineer")
        capsys.readouterr()
    run(monkeypatch, "plan", db, "2", "--version", "1", "--action", "Look up the team")
    capsys.readouterr()
    run(monkeypatch, "move", db, "3", "withdrawn", "--version", "1")
    capsys.readouterr()

    run(monkeypatch, "dashboard", db, "--today", "2030-01-03")
    output = json.loads(capsys.readouterr().out)
    assert [item["id"] for item in output["needs_action"]] == [1]
    assert [item["id"] for item in output["next_actions"]] == [2]
    assert not output["upcoming"]

    run(monkeypatch, "dashboard", db, "--today", "2030-01-03", "--format", "text")
    assert "No next action (1)\n  #1 Needs plan | Engineer" in capsys.readouterr().out


def test_sample_week_review(monkeypatch, capsys, tmp_path):
    db = str(tmp_path / "sample.sqlite3")

    def call(*args):
        run(monkeypatch, args[0], db, *args[1:])
        return capsys.readouterr().out

    call("init")
    roles = ("Overdue", "Today", "Upcoming", "Unplanned", "Undated", "Closed")
    ids = {
        role: str(json.loads(call("add", "--company", "Synthetic Co", "--role", role))["id"])
        for role in roles
    }
    for role, due in (
        ("Overdue", "2030-01-07"),
        ("Today", "2030-01-09"),
        ("Upcoming", "2030-01-11"),
        ("Closed", "2030-01-08"),
    ):
        call("plan", ids[role], "--version", "1", "--action", "Check in", "--due", due)
    call("plan", ids["Undated"], "--version", "1", "--action", "Research later")

    monday = json.loads(call("dashboard", "--today", "2030-01-07"))
    assert [row["role"] for row in monday["due_today"]] == ["Overdue"]
    assert [row["role"] for row in monday["upcoming"]] == ["Closed", "Today", "Upcoming"]

    call("move", ids["Closed"], "applied", "--version", "2", "--today", "2030-01-08")
    call("move", ids["Closed"], "withdrawn", "--version", "3", "--today", "2030-01-09")
    wednesday = json.loads(call("dashboard", "--today", "2030-01-09"))
    assert wednesday["active_count"] == 5
    assert [row["role"] for row in wednesday["overdue"]] == ["Overdue"]
    assert [row["role"] for row in wednesday["due_today"]] == ["Today"]
    assert [row["role"] for row in wednesday["upcoming"]] == ["Upcoming"]
    assert [row["role"] for row in wednesday["needs_action"]] == ["Unplanned"]
    assert [row["role"] for row in wednesday["next_actions"]] == [
        "Overdue", "Today", "Upcoming", "Undated",
    ]
    text = call("dashboard", "--today", "2030-01-09", "--format", "text")
    for heading in ("Overdue", "Due today", "Upcoming", "No next action"):
        assert f"{heading} (1)" in text

    closed = json.loads(call("show", ids["Closed"]))
    assert closed["stage"] == "withdrawn"
    assert closed["next_action"] is None
    assert closed["next_action_due"] is None
    history = json.loads(call("history", ids["Closed"]))
    assert history[-1]["details"] == {"cleared_action": "Check in", "cleared_due": "2030-01-08"}


@pytest.mark.parametrize("date_value", ["20300109", "2030-W02-3", "2030-02-30"])
def test_invalid_cli_date_does_not_change_pending_action(
    date_value, monkeypatch, capsys, tmp_path
):
    db = str(tmp_path / "jobos.sqlite3")
    run(monkeypatch, "add", db, "--company", "Example Co", "--role", "Engineer")
    capsys.readouterr()
    with pytest.raises(SystemExit) as exc:
        run(monkeypatch, "plan", db, "1", "--version", "1", "--action", "Follow up",
            "--due", date_value)
    assert exc.value.code == 2
    assert "dates must use YYYY-MM-DD" in capsys.readouterr().err

    run(monkeypatch, "show", db, "1")
    details = json.loads(capsys.readouterr().out)
    assert details["version"] == 1
    assert details["next_action"] is None


def test_blank_due_does_not_clear_existing_schedule(monkeypatch, capsys, tmp_path):
    db = str(tmp_path / "jobos.sqlite3")
    run(monkeypatch, "add", db, "--company", "Example Co", "--role", "Engineer")
    capsys.readouterr()
    run(
        monkeypatch, "plan", db, "1", "--version", "1",
        "--action", "Original action", "--due", "2030-01-09",
    )
    original = json.loads(capsys.readouterr().out)

    with pytest.raises(SystemExit) as exc:
        run(
            monkeypatch, "plan", db, "1", "--version", "2",
            "--action", "Updated action", "--due", "",
        )
    assert exc.value.code == 2
    assert "dates must use YYYY-MM-DD" in capsys.readouterr().err

    run(monkeypatch, "show", db, "1")
    details = json.loads(capsys.readouterr().out)
    for field in ("next_action", "next_action_due", "version"):
        assert details[field] == original[field]
    run(monkeypatch, "history", db, "1")
    assert len(json.loads(capsys.readouterr().out)) == 2


existing_ledger_commands = pytest.mark.parametrize(
    ("command", "tail"),
    [
        ("dashboard", ()), ("history", ("1",)), ("list", ()), ("show", ("1",)),
        ("move", ("1", "applied", "--version", "1")),
        ("plan", ("1", "--action", "Follow up", "--version", "1")),
    ],
)


@existing_ledger_commands
def test_missing_database_reports_path_without_creating_it(
    command, tail, monkeypatch, capsys, tmp_path
):
    db = tmp_path / "typo" / "jobos.sqlite3"
    with pytest.raises(SystemExit) as exc:
        run(monkeypatch, command, str(db), *tail)
    assert exc.value.code == 2
    output = capsys.readouterr()
    assert f"JobOS database not found: {db}" in output.err
    assert not output.out
    assert not db.parent.exists()


@existing_ledger_commands
def test_unrelated_database_is_not_modified(command, tail, monkeypatch, capsys, tmp_path):
    db = tmp_path / "other.sqlite3"
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE unrelated (value TEXT)")
    before = db.read_bytes()

    with pytest.raises(SystemExit) as exc:
        run(monkeypatch, command, str(db), *tail)
    assert exc.value.code == 2
    assert f"Not an initialized JobOS database: {db}" in capsys.readouterr().err
    assert db.read_bytes() == before


def test_dashboard_reads_initialized_ledger_without_modifying_it(monkeypatch, capsys, tmp_path):
    db = tmp_path / "jobos #1 100%.sqlite3"
    run(monkeypatch, "init", str(db))
    capsys.readouterr()
    before = db.read_bytes()

    run(monkeypatch, "dashboard", str(db), "--today", "2030-01-09")
    assert json.loads(capsys.readouterr().out)["active_count"] == 0
    assert db.read_bytes() == before
