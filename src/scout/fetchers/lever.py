"""Lever job boards.

``https://api.lever.co/v0/postings/{org}?mode=json``

The list endpoint returns full postings, description included, so no detail
fetch is needed. ``workplaceType`` ("remote", "hybrid", "onsite") is Lever's
own arrangement field and is the cleanest remote signal it offers; the
location text often reads "Bangalore, India - Remote" as well.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..config import Config
from ..http import PoliteClient
from ..models import Job

BASE = "https://api.lever.co/v0/postings/{org}?mode=json"


def _compensation(item: dict) -> str | None:
    salary = item.get("salaryRange") or {}
    low, high = salary.get("min"), salary.get("max")
    if not low:
        return None
    currency = salary.get("currency") or ""
    prefix = "$" if currency == "USD" else f"{currency} "
    text = f"{prefix}{low:,}" + (f" – {prefix}{high:,}" if high and high != low else "")
    interval = (salary.get("interval") or "").replace("-", " ")
    return f"{text} ({interval})" if interval else text


def parse(payload: list, org: str) -> list[Job]:
    """Normalise one Lever board payload (a JSON list) into jobs."""
    jobs: list[Job] = []
    for item in payload if isinstance(payload, list) else []:
        cats = item.get("categories") or {}
        locations = cats.get("allLocations") or ([cats["location"]] if cats.get("location") else [])
        created = item.get("createdAt")
        workplace = item.get("workplaceType")
        jobs.append(
            Job(
                source="lever",
                org=org,
                external_id=str(item.get("id") or ""),
                title=item.get("text") or "",
                company=org,
                url=item.get("hostedUrl") or "",
                apply_url=item.get("applyUrl") or item.get("hostedUrl") or "",
                locations=[loc for loc in locations if loc],
                remote_flag=True if workplace == "remote" else (False if workplace else None),
                compensation=_compensation(item),
                department=cats.get("team") or cats.get("department"),
                description=(item.get("descriptionPlain") or "")[:2000],
                posted_at=datetime.fromtimestamp(created / 1000, tz=timezone.utc)
                if created
                else None,
            )
        )
    return jobs


def fetch(client: PoliteClient, config: Config) -> list[Job]:
    """Poll every configured Lever org. A 404 org is skipped, not fatal."""
    jobs: list[Job] = []
    for org in config.source("lever").get("orgs") or []:
        payload = client.get_json(BASE.format(org=org))
        if payload:
            jobs.extend(parse(payload, org))
    return jobs
