"""Command-line entry point."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone

from .config import ConfigError, load_config
from .digest import render
from .fetchers import SOURCES
from .private import (
    STATUSES,
    Tracker,
    load_preferences,
    private_dir,
    tracked_urls,
    unset_preferences,
)
from .store import SnapshotStore

FITS = ("strong", "good", "weak", "no")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scout",
        description="Find India-eligible remote senior engineering roles and report what is new.",
    )
    parser.add_argument("--config", help="path to config.yaml (default: ./config.yaml)")
    parser.add_argument(
        "--state-dir", help="where run snapshots live (default: ~/.local/share/scout)"
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="log each source as it is polled"
    )
    sub = parser.add_subparsers(dest="command")

    run_cmd = sub.add_parser("run", help="poll sources, diff against the last run, print a digest")
    run_cmd.add_argument(
        "--source",
        action="append",
        choices=sorted(SOURCES),
        help="restrict to one source (repeatable)",
    )
    run_cmd.add_argument(
        "--all", action="store_true", help="report everything matching, not just new"
    )
    run_cmd.add_argument("--show-excluded", action="store_true", help="include filtered-out roles")
    run_cmd.add_argument("--dry-run", action="store_true", help="do not write a snapshot")
    run_cmd.add_argument("-o", "--output", help="write the digest to a file instead of stdout")

    sub.add_parser("history", help="list stored run snapshots")

    sub.add_parser("prefs", help="validate private preferences and show where they live")

    apps_cmd = sub.add_parser("apps", help="track applications (private, outside the repo)")
    apps_sub = apps_cmd.add_subparsers(dest="apps_command")
    apps_sub.add_parser("list", help="list tracked applications")
    add_cmd = apps_sub.add_parser("add", help="start tracking a posting")
    add_cmd.add_argument("company")
    add_cmd.add_argument("role")
    add_cmd.add_argument("--url", default="")
    add_cmd.add_argument("--status", default="evaluating", choices=STATUSES)
    add_cmd.add_argument("--fit", default="", choices=["", *FITS])
    add_cmd.add_argument("--notes", default="")
    set_cmd = apps_sub.add_parser("set", help="update a tracked application")
    set_cmd.add_argument("id")
    set_cmd.add_argument("--status", choices=STATUSES)
    set_cmd.add_argument("--fit", choices=FITS)
    set_cmd.add_argument("--url")
    set_cmd.add_argument("--notes")
    dir_cmd = apps_sub.add_parser("dir", help="print (and create) an application's folder")
    dir_cmd.add_argument("id")

    prep_cmd = sub.add_parser(
        "prep", help="fetch, register and brief one posting before evaluating it"
    )
    prep_cmd.add_argument("url", nargs="?", help="Ashby, Greenhouse or Lever posting URL")
    prep_cmd.add_argument("--org", help="board slug, when the URL doesn't show it")
    prep_cmd.add_argument("--text", help="file with pasted posting text (e.g. from LinkedIn)")
    prep_cmd.add_argument("--company", help="company name (required with --text)")
    prep_cmd.add_argument("--role", help="role title (required with --text)")

    pdf_cmd = sub.add_parser("pdf", help="render an HTML resume to PDF with headless Chrome")
    pdf_cmd.add_argument("html")
    pdf_cmd.add_argument("-o", "--output", help="default: same name with .pdf")
    prune_cmd = sub.add_parser("prune", help="delete old snapshots")
    prune_cmd.add_argument("--keep", type=int, default=60, help="how many to keep (default: 60)")
    return parser


def _cmd_run(args: argparse.Namespace) -> int:
    from .runner import run as execute_run

    config = load_config(args.config)
    store = SnapshotStore(args.state_dir)
    outcome = execute_run(
        config,
        store,
        only=args.source,
        report_all=args.all,
        show_excluded=args.show_excluded,
        dry_run=args.dry_run,
    )
    digest = render(
        outcome.diff,
        config,
        sources_ok=outcome.sources_ok,
        sources_failed=outcome.sources_failed,
        total_matched=len(outcome.reported),
        dead_urls=outcome.dead_urls,
        applied_urls=tracked_urls(),
        prefs=_maybe_preferences(),
        applications=_application_checks(config, outcome),
        show_excluded=args.show_excluded,
        now=datetime.now(timezone.utc),
    )
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(digest)
        print(
            f"wrote {args.output} ({len(outcome.diff.new)} new, "
            f"{len(outcome.diff.disappeared)} disappeared)"
        )
    else:
        print(digest)
    # A run where every source failed is a failed run, and should wake a cron job.
    return 1 if outcome.sources_failed and not outcome.sources_ok else 0


def _application_checks(config, outcome) -> list | None:
    """Live applications against everything fetched this run; never fails a run."""
    from .private import application_checks

    try:
        apps = Tracker().load()
    except Exception:  # noqa: BLE001 — a broken tracker must not break the digest
        return None
    polled = {
        name: set(config.source(name).get("orgs") or [])
        for name in ("ashby", "greenhouse", "lever")
    }
    return application_checks(apps, outcome.seen_ids, polled, outcome.sources_ok) or None


def _maybe_preferences() -> dict | None:
    """Preferences if the private file exists; a broken file warns, never fails a run."""
    if not (private_dir() / "preferences.yaml").exists():
        return None
    try:
        return load_preferences()
    except ConfigError as exc:
        print(f"warning: ignoring preferences ({exc})", file=sys.stderr)
        return None


def _cmd_history(args: argparse.Namespace) -> int:
    store = SnapshotStore(args.state_dir)
    paths = store.snapshot_paths()
    if not paths:
        print(f"no snapshots yet in {store.runs_dir}")
        return 0
    print(f"{len(paths)} snapshot(s) in {store.runs_dir}:")
    for path in paths:
        print(f"  {path.name}  ({path.stat().st_size / 1024:.1f} KiB)")
    return 0


def _cmd_prune(args: argparse.Namespace) -> int:
    store = SnapshotStore(args.state_dir)
    removed = store.prune(keep=args.keep)
    print(f"removed {removed} snapshot(s), kept up to {args.keep}")
    return 0


def _cmd_prefs(args: argparse.Namespace) -> int:
    prefs = load_preferences()
    print(f"preferences OK: {private_dir() / 'preferences.yaml'}")
    for rule in prefs["work_arrangements"]:
        cities = ", ".join(rule.get("cities") or []) or "-"
        print(f"  {rule['kind']:<7} {cities:<40} priority {rule['priority']}")
    for path in unset_preferences(prefs):
        print(f"  unset: {path}")
    return 0


def _cmd_apps(args: argparse.Namespace) -> int:
    tracker = Tracker()
    sub = args.apps_command or "list"
    if sub == "list":
        apps = tracker.load()
        if not apps:
            print(f"no applications tracked yet in {tracker.path}")
            return 0
        for app in sorted(apps, key=lambda a: (a.status, a.updated), reverse=True):
            fit = f" fit:{app.fit}" if app.fit else ""
            print(f"{app.updated}  {app.status:<12} {app.id}{fit}")
            print(f"            {app.role} — {app.company}  {app.url}")
        return 0
    if sub == "add":
        app = tracker.add(
            args.company, args.role, args.url, status=args.status, fit=args.fit, notes=args.notes
        )
        folder = tracker.folder(app)
        folder.mkdir(parents=True, exist_ok=True)
        print(f"tracking {app.id} ({app.status})\n{folder}")
        return 0
    if sub == "set":
        app = tracker.update(
            args.id, status=args.status, fit=args.fit, url=args.url, notes=args.notes
        )
        print(f"{app.id}: {app.status}")
        return 0
    if sub == "dir":
        matches = [a for a in tracker.load() if a.id == args.id]
        if not matches:
            raise ConfigError(f"no application with id {args.id!r}")
        folder = tracker.folder(matches[0])
        folder.mkdir(parents=True, exist_ok=True)
        print(folder)
        return 0
    return 2


def _cmd_prep(args: argparse.Namespace) -> int:
    from .prep import prep

    app_id, folder = prep(
        load_config(args.config),
        _maybe_preferences(),
        url=args.url,
        org=args.org,
        text_file=args.text,
        company=args.company,
        role=args.role,
    )
    print(f"{app_id}\n{folder / 'brief.md'}")
    return 0


def _cmd_pdf(args: argparse.Namespace) -> int:
    from .pdf import render_pdf

    out, pages = render_pdf(args.html, args.output)
    print(f"wrote {out} ({pages} page{'s' if pages != 1 else ''})")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    handlers = {
        "run": _cmd_run,
        "history": _cmd_history,
        "prune": _cmd_prune,
        "prefs": _cmd_prefs,
        "apps": _cmd_apps,
        "pdf": _cmd_pdf,
        "prep": _cmd_prep,
    }
    handler = handlers.get(args.command or "run")
    if handler is None:
        build_parser().print_help()
        return 2
    try:
        return handler(args)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
