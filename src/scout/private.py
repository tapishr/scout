"""The operator's private files: preferences, profile, and application tracker.

The repo is public, so nothing personal may live in it. These files sit in a
private directory instead, resolved in this order:

1. ``$SCOUT_HOME``
2. ``~/.config/scout`` — the same directory :mod:`scout.secrets` already reads

Layout::

    preferences.yaml      what a role must offer (template: preferences.example.yaml)
    profile.md            the resume bullet bank every tailored resume draws from
    applications.yaml     the tracker, managed by ``scout apps``
    applications/<slug>/  per-posting folder: posting, fit report, resume, answers

The tracker exists so that a pulled requisition is noticed against the roles
you actually applied to — see :func:`tracked_urls` and the digest's
"Disappeared" section.
"""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from .config import ConfigError

PREFERENCES_FILE = "preferences.yaml"
PROFILE_FILE = "profile.md"
APPLICATIONS_FILE = "applications.yaml"
APPLICATIONS_DIR = "applications"

#: Lifecycle of one application. ``pulled`` is set when the posting disappears.
STATUSES = (
    "evaluating",
    "drafted",
    "applied",
    "interviewing",
    "offer",
    "rejected",
    "withdrawn",
    "pulled",
    "skipped",
)
#: Statuses where a disappearing posting matters to the operator.
LIVE_STATUSES = frozenset({"applied", "interviewing"})

_ARRANGEMENT_KINDS = {"remote", "hybrid", "onsite", "travel"}


def private_dir(explicit: str | Path | None = None) -> Path:
    """Where the private files live: explicit path, ``$SCOUT_HOME``, then default."""
    if explicit:
        return Path(explicit).expanduser()
    from_env = os.environ.get("SCOUT_HOME")
    if from_env:
        return Path(from_env).expanduser()
    return Path.home() / ".config" / "scout"


# --------------------------------------------------------------------------- #
# Preferences
# --------------------------------------------------------------------------- #


def load_preferences(home: str | Path | None = None) -> dict[str, Any]:
    """Load and validate ``preferences.yaml``.

    Kept as a plain dict: its only consumers are the fit check and a human, and
    the schema will be edited far more often than code reads it. Validation is
    limited to the structure a typo would silently break.
    """
    path = private_dir(home) / PREFERENCES_FILE
    if not path.exists():
        raise ConfigError(
            f"no preferences at {path} — copy preferences.example.yaml there and edit it"
        )
    try:
        with open(path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
    except yaml.YAMLError as exc:
        # Surface as ConfigError so a daily run warns and renders without
        # preferences instead of crashing on a hand-edit typo.
        raise ConfigError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a mapping")
    validate_preferences(data, source=str(path))
    return data


def validate_preferences(data: dict[str, Any], *, source: str = "preferences") -> None:
    """Raise :class:`ConfigError` on structure that would mislead a fit check."""
    rules = data.get("work_arrangements")
    if not isinstance(rules, list) or not rules:
        raise ConfigError(f"{source}: work_arrangements must be a non-empty list")
    for i, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise ConfigError(f"{source}: work_arrangements[{i}] must be a mapping")
        kind = rule.get("kind")
        if kind not in _ARRANGEMENT_KINDS:
            raise ConfigError(
                f"{source}: work_arrangements[{i}].kind must be one of "
                f"{sorted(_ARRANGEMENT_KINDS)}, got {kind!r}"
            )
        priority = rule.get("priority")
        if not (priority == "reject" or (isinstance(priority, int) and priority >= 1)):
            raise ConfigError(
                f"{source}: work_arrangements[{i}].priority must be a positive int or 'reject'"
            )
    bands = (data.get("compensation") or {}).get("bands", [])
    if not isinstance(bands, list):
        raise ConfigError(f"{source}: compensation.bands must be a list")
    for i, band in enumerate(bands):
        floor = band.get("min") if isinstance(band, dict) else None
        if floor is not None and not isinstance(floor, (int, float)):
            raise ConfigError(f"{source}: compensation.bands[{i}].min must be a number or null")

    exception = (data.get("employment") or {}).get("contract_exception")
    if exception is not None:
        if not isinstance(exception, dict):
            raise ConfigError(f"{source}: employment.contract_exception must be a mapping")
        for key in ("min_total", "max_duration_months"):
            value = exception.get(key)
            if value is not None and not isinstance(value, (int, float)):
                raise ConfigError(f"{source}: employment.contract_exception.{key} must be a number")


def unset_preferences(data: dict[str, Any]) -> list[str]:
    """Dotted paths of preferences left as ``null`` — worth asking the operator about."""
    missing: list[str] = []
    for i, band in enumerate((data.get("compensation") or {}).get("bands", [])):
        if isinstance(band, dict) and band.get("min") is None:
            missing.append(f"compensation.bands[{i}].min ({band.get('employer_based', '?')})")
    return missing


# --------------------------------------------------------------------------- #
# Application tracker
# --------------------------------------------------------------------------- #


@dataclass
class Application:
    """One posting the operator has looked at seriously."""

    id: str
    company: str
    role: str
    url: str = ""
    status: str = "evaluating"
    fit: str = ""  # strong | good | weak | no — set by the fit check
    added: str = field(default_factory=lambda: date.today().isoformat())
    updated: str = field(default_factory=lambda: date.today().isoformat())
    notes: str = ""


def slugify(*parts: str) -> str:
    """``("Acme Inc", "Staff Engineer")`` → ``"acme-inc-staff-engineer"``."""
    text = "-".join(p for p in parts if p).lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:80]


class Tracker:
    """Reads and writes ``applications.yaml``. Small enough to rewrite whole."""

    def __init__(self, home: str | Path | None = None) -> None:
        self.home = private_dir(home)
        self.path = self.home / APPLICATIONS_FILE

    def load(self) -> list[Application]:
        if not self.path.exists():
            return []
        with open(self.path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
        rows = data.get("applications") or []
        known = set(Application.__dataclass_fields__)
        return [Application(**{k: str(v) for k, v in row.items() if k in known}) for row in rows]

    def save(self, apps: list[Application]) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        header = (
            "# Application tracker. PRIVATE — not in the scout repo.\n"
            "# Managed by `scout apps`; safe to edit by hand.\n"
            f"# status: {' | '.join(STATUSES)}\n"
        )
        body = yaml.safe_dump(
            {"applications": [asdict(a) for a in apps]}, sort_keys=False, allow_unicode=True
        )
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(header + body, encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    def add(self, company: str, role: str, url: str = "", **extra: str) -> Application:
        apps = self.load()
        if url and any(a.url == url for a in apps):
            raise ConfigError(f"already tracked: {url}")
        base = slugify(company, role)
        slug, n = base, 2
        while any(a.id == slug for a in apps):
            slug, n = f"{base}-{n}", n + 1
        app = Application(id=slug, company=company, role=role, url=url, **extra)
        if app.status not in STATUSES:
            raise ConfigError(f"status must be one of {STATUSES}, got {app.status!r}")
        apps.append(app)
        self.save(apps)
        return app

    def update(self, app_id: str, **changes: str) -> Application:
        apps = self.load()
        for app in apps:
            if app.id == app_id:
                if changes.get("status") is not None and changes["status"] not in STATUSES:
                    raise ConfigError(f"status must be one of {STATUSES}")
                for key, value in changes.items():
                    if value is not None:
                        setattr(app, key, value)
                app.updated = date.today().isoformat()
                self.save(apps)
                return app
        raise ConfigError(f"no application with id {app_id!r} — see `scout apps list`")

    def folder(self, app: Application) -> Path:
        """The per-posting working folder for tailored materials."""
        return self.home / APPLICATIONS_DIR / app.id


def tracked_urls(home: str | Path | None = None) -> dict[str, Application]:
    """Live applications keyed by posting URL, for flagging pulled requisitions.

    Never raises: a missing or unreadable tracker must not break a digest run.
    """
    try:
        apps = Tracker(home).load()
    except (OSError, yaml.YAMLError, TypeError):
        return {}
    return {a.url: a for a in apps if a.url and a.status in LIVE_STATUSES}


def application_checks(
    apps: list[Application],
    seen_ids: set[tuple[str, str, str]],
    polled: dict[str, set[str]],
    sources_ok: list[str],
) -> list[tuple[Application, str]]:
    """Whether each live application's posting is still listed.

    ``polled`` maps an ATS source to the org slugs it polled this run. Only
    postings on a polled board can be checked; the rest say so rather than
    pretend. Never raises: a malformed URL just can't be checked.
    """
    from .prep import parse_ref

    out: list[tuple[Application, str]] = []
    for app in apps:
        if app.status not in LIVE_STATUSES:
            continue
        try:
            ref = parse_ref(app.url) if app.url else None
        except ConfigError:
            ref = None
        orgs = {o.lower() for o in polled.get(ref.ats, set())} if ref else set()
        if ref is None or ref.org.lower() not in orgs:
            out.append((app, "not on a board scout polls — can't check"))
        elif ref.ats not in sources_ok:
            out.append((app, f"{ref.ats} failed this run — not checked"))
        elif (ref.ats, ref.org.lower(), ref.job_id) in seen_ids:
            out.append((app, "still listed"))
        else:
            out.append((app, "⚠ no longer listed — pulled, filled, or the board moved"))
    return out
