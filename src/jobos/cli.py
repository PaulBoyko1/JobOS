"""Command line entry point for a local JobOS database."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from jobos.domain import Application, parse_stage
from jobos.service import Dashboard, JobOS
from jobos.store import ApplicationEvent, ApplicationStore, ConcurrencyError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobos", description="Local-first career operations")
    commands = parser.add_subparsers(dest="command", required=True)

    init_parser = commands.add_parser("init", help="create a JobOS database")
    init_parser.add_argument("database", type=Path)

    add_parser = commands.add_parser("add", help="record a new application")
    _add_database_argument(add_parser)
    add_parser.add_argument("--company", required=True)
    add_parser.add_argument("--role", required=True)
    add_parser.add_argument("--source")
    add_parser.add_argument("--priority", type=int, default=3)
    add_parser.add_argument("--notes", default="")

    move_parser = commands.add_parser("move", help="advance an application stage")
    _add_database_argument(move_parser)
    move_parser.add_argument("application_id", type=int)
    move_parser.add_argument("target")
    move_parser.add_argument("--version", type=int, required=True)
    move_parser.add_argument("--today", default=date.today().isoformat())

    plan_parser = commands.add_parser("plan", help="set or clear the next action")
    _add_database_argument(plan_parser)
    plan_parser.add_argument("application_id", type=int)
    plan_parser.add_argument("--action")
    plan_parser.add_argument("--due")
    plan_parser.add_argument("--version", type=int, required=True)

    list_parser = commands.add_parser("list", help="list applications")
    _add_database_argument(list_parser)
    list_parser.add_argument("--stage")

    show_parser = commands.add_parser("show", help="show one application with notes")
    _add_database_argument(show_parser)
    show_parser.add_argument("application_id", type=int)

    history_parser = commands.add_parser("history", help="show an application's event history")
    _add_database_argument(history_parser)
    history_parser.add_argument("application_id", type=int)

    dashboard_parser = commands.add_parser("dashboard", help="show today’s decision queue")
    _add_database_argument(dashboard_parser)
    dashboard_parser.add_argument("--today", default=date.today().isoformat())
    dashboard_parser.add_argument("--format", choices=("json", "text"), default="json")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.command == "init":
            ApplicationStore(args.database).initialize()
            print(f"Initialized {args.database}")
            return

        read_only = args.command in {"dashboard", "history", "list", "show"}
        if read_only and not args.database.is_file():
            raise ValueError(f"JobOS database not found: {args.database}")

        service = JobOS(ApplicationStore(args.database, read_only=read_only))
        if args.command == "add":
            _print_application(
                service.add_application(
                    company=args.company,
                    role=args.role,
                    source=args.source,
                    priority=args.priority,
                    notes=args.notes,
                )
            )
        elif args.command == "move":
            _print_application(
                service.move(
                    application_id=args.application_id,
                    target=parse_stage(args.target),
                    expected_version=args.version,
                    today=_parse_date(args.today),
                )
            )
        elif args.command == "plan":
            _print_application(
                service.plan_next_action(
                    application_id=args.application_id,
                    action=args.action,
                    due=_parse_date(args.due) if args.due is not None else None,
                    expected_version=args.version,
                )
            )
        elif args.command == "list":
            stage = parse_stage(args.stage) if args.stage else None
            for application in service.applications(stage=stage):
                _print_application(application)
        elif args.command == "show":
            _print_application(service.application(args.application_id), include_details=True)
        elif args.command == "history":
            _print_history(service.history(args.application_id))
        elif args.command == "dashboard":
            today = _parse_date(args.today)
            dashboard = service.dashboard(today=today)
            if args.format == "text":
                _print_dashboard_text(dashboard, today=today)
            else:
                _print_dashboard(dashboard)
        else:  # pragma: no cover
            raise RuntimeError(f"unsupported command: {args.command}")
    except (ConcurrencyError, KeyError, ValueError) as exc:
        parser.error(str(exc))


def _add_database_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("database", type=Path)


def _parse_date(value: str) -> date:
    try:
        result = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("dates must use YYYY-MM-DD") from exc
    if result.isoformat() != value:
        raise ValueError("dates must use YYYY-MM-DD")
    return result


def _print_application(application: Application, *, include_details: bool = False) -> None:
    payload = {
        "id": application.id,
        "company": application.company,
        "role": application.role,
        "stage": application.stage.value,
        "priority": application.priority,
        "applied_on": application.applied_on.isoformat() if application.applied_on else None,
        "next_action": application.next_action,
        "next_action_due": (
            application.next_action_due.isoformat() if application.next_action_due else None
        ),
        "version": application.version,
    }
    if include_details:
        payload.update(
            source=application.source,
            notes=application.notes,
            created_at=application.created_at.isoformat(),
            updated_at=application.updated_at.isoformat(),
        )
    print(json.dumps(payload, sort_keys=True))


def _print_history(events: list[ApplicationEvent]) -> None:
    print(
        json.dumps(
            [
                {
                    "id": event.id,
                    "application_id": event.application_id,
                    "event_type": event.event_type,
                    "from_stage": event.from_stage.value if event.from_stage else None,
                    "to_stage": event.to_stage.value if event.to_stage else None,
                    "details": event.details,
                    "happened_at": event.happened_at.isoformat(),
                }
                for event in events
            ],
            sort_keys=True,
        )
    )


def _print_dashboard(dashboard: Dashboard) -> None:
    summary = {
        "active_count": dashboard.active_count,
        "overdue": [_dashboard_item(application) for application in dashboard.overdue],
        "due_today": [_dashboard_item(application) for application in dashboard.due_today],
        "upcoming": [_dashboard_item(application) for application in dashboard.upcoming],
        "offers": [_dashboard_item(application) for application in dashboard.offers],
        "next_actions": [_dashboard_item(application) for application in dashboard.next_actions],
        "needs_action": [_dashboard_item(application) for application in dashboard.needs_action],
    }
    print(json.dumps(summary, indent=2))


def _print_dashboard_text(dashboard: Dashboard, *, today: date) -> None:
    print(f"JobOS dashboard | {today.isoformat()}")
    print(f"Active applications: {dashboard.active_count}")
    sections = (
        ("Overdue", dashboard.overdue),
        ("Due today", dashboard.due_today),
        ("Upcoming", dashboard.upcoming),
        ("Offers", dashboard.offers),
        ("Next actions", dashboard.next_actions),
        ("No next action", dashboard.needs_action),
    )
    for label, applications in sections:
        print(f"\n{label} ({len(applications)})")
        if not applications:
            print("  None")
        for application in applications:
            line = f"  #{application.id} {application.company} | {application.role}"
            if application.next_action:
                line += f" | {application.next_action}"
            if application.next_action_due:
                line += f" (due {application.next_action_due.isoformat()})"
            print(line)


def _dashboard_item(application: Application) -> dict[str, str | int | None]:
    return {
        "id": application.id,
        "company": application.company,
        "role": application.role,
        "stage": application.stage.value,
        "next_action": application.next_action,
        "next_action_due": (
            application.next_action_due.isoformat() if application.next_action_due else None
        ),
    }
