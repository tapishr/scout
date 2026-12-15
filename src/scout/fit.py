"""Rank classified postings against the operator's private preferences.

The geography buckets in :mod:`scout.filters` answer "can someone in India hold
this role?". This module answers the next question, "is it the kind of role the
operator wants?", using ``preferences.yaml`` (see :mod:`scout.private`).

It is a ranking, never a filter. Every posting gets a tier and a reason, and
the digest prints all of them — a posting that fails a preference is listed
compactly with why, not dropped. The full judgement (pay research, employer
tier, working hours) still belongs to a human or the evaluate-job skill; this
only reads what the posting itself states.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .filters import (
    PRIORITY_FOREIGN_RESTRICTED,
    PRIORITY_UNQUALIFIED_REMOTE,
)
from .models import Bucket, ScoutedJob

#: Tiers, best first. ``fails`` and ``unlikely`` are still printed.
TIER_ORDER = ["priority-1", "priority-2", "check", "low", "unlikely", "fails"]

_INDIA_CITY_ALIASES = {
    "bangalore": "bengaluru",
    "gurgaon": "gurugram",
    "bombay": "mumbai",
}


@dataclass
class Fit:
    tier: str
    reasons: list[str] = field(default_factory=list)


def _norm(city: str) -> str:
    city = city.strip().lower()
    return _INDIA_CITY_ALIASES.get(city, city)


def _cities(rule: dict[str, Any]) -> set[str]:
    return {_norm(c) for c in rule.get("cities") or []}


def _rule_priority(prefs: dict[str, Any], kinds: tuple[str, ...], city: str | None) -> Any:
    """Priority of the first rule matching any of ``kinds`` and ``city``, else None."""
    for rule in prefs.get("work_arrangements") or []:
        if rule.get("kind") not in kinds:
            continue
        cities = _cities(rule)
        if not cities or "any" in cities or (city and _norm(city) in cities):
            return rule.get("priority")
    return None


def _tier_for(priority: Any) -> str:
    if priority == "reject":
        return "fails"
    if priority == 1:
        return "priority-1"
    if isinstance(priority, int):
        return "priority-2"
    return "check"


_MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*([kK])?")


def usd_range(text: str | None) -> tuple[float, float] | None:
    """``"$153K – $210.5K • Offers Equity"`` → ``(153000.0, 210500.0)``.

    Only dollar-denominated annual figures are read; anything that looks hourly
    or monthly is ignored rather than misread.
    """
    if not text or re.search(r"/\s*(hr|hour|mo|month)|per (hour|month)|hourly", text, re.I):
        return None
    values = []
    for number, k in _MONEY.findall(text):
        value = float(number.replace(",", ""))
        if k:
            value *= 1000
        if value >= 10000:  # skip stipends like "$1,500 allowance" misparsed as pay
            values.append(value)
    if not values:
        return None
    return min(values), max(values)


def _usd_floor(prefs: dict[str, Any]) -> float | None:
    for band in (prefs.get("compensation") or {}).get("bands") or []:
        if band.get("employer_based") == "outside-home-country" and band.get("currency") == "USD":
            return band.get("min")
    return None


def _cities_in(blob: str, cities: list[str]) -> list[str]:
    found = []
    for city in cities:
        if re.search(rf"\b{re.escape(city)}\b", blob):
            norm = _norm(city)
            if norm not in found:
                found.append(norm)
    return found


def assess(
    scouted: ScoutedJob,
    prefs: dict[str, Any],
    office_cities: list[str],
    now: datetime | None = None,
) -> Fit:
    """Place one posting in a preference tier, with the reasons a reader needs."""
    job, cls = scouted.job, scouted.classification
    blob = job.location_blob
    home = _norm((prefs.get("home") or {}).get("city", ""))
    offices = _cities_in(blob, office_cities)
    reasons: list[str] = []

    if job.source == "email" and not job.locations:
        fit = Fit("check", ["from your saved alert; the email gives no location"])
    elif cls.bucket is Bucket.REMOTE_INDIA_ONLY:
        fit = Fit(_tier_for(_rule_priority(prefs, ("remote",), None)), ["remote from India"])
    elif cls.bucket is Bucket.REMOTE_INDIA_OR_OFFICE:
        if home and home in offices:
            fit = Fit(
                _tier_for(_rule_priority(prefs, ("onsite", "hybrid"), home)),
                [f"remote from India, or the {home} office"],
            )
        else:
            fit = Fit(
                _tier_for(_rule_priority(prefs, ("remote",), None)),
                [
                    f"remote from India; {', '.join(offices) or 'an Indian office'} also listed "
                    "— confirm it stays remote"
                ],
            )
    elif home and home in offices:
        fit = Fit(
            _tier_for(_rule_priority(prefs, ("onsite", "hybrid"), home)),
            [f"based in {home}; India-paid, so pay and employer tier must clear your band"],
        )
    elif offices:
        city = offices[0]
        # Postings rarely say hybrid vs on-site; LinkedIn alert locations do,
        # as "(Hybrid)" / "(On-site)". Use the stated mode when there is one,
        # otherwise the best mode the preferences accept for this city.
        stated = (
            "onsite" if re.search(r"on-?site", blob) else ("hybrid" if "hybrid" in blob else None)
        )
        modes = (stated,) if stated else ("hybrid", "onsite", "travel")
        accepted = {
            m: p for m in modes if (p := _rule_priority(prefs, (m,), city)) not in (None, "reject")
        }
        if accepted:
            mode = min(accepted, key=lambda m: accepted[m])
            label = {"travel": "remote with occasional travel"}.get(mode, mode)
            fit = Fit(
                _tier_for(accepted[mode]),
                [
                    f"{city}: {label} is priority {accepted[mode]} in your preferences"
                    + ("" if stated else " (mode not stated — confirm)")
                ],
            )
        else:
            fit = Fit(
                "fails",
                [
                    f"office in {city}; {stated or 'onsite or hybrid'} there is "
                    "outside your preferences"
                ],
            )
    elif cls.review_priority == PRIORITY_UNQUALIFIED_REMOTE:
        fit = Fit("check", ['"Remote" with no country stated — ask whether India is eligible'])
    elif cls.review_priority == PRIORITY_FOREIGN_RESTRICTED:
        fit = Fit("unlikely", [cls.reasons[0] if cls.reasons else "remote, restricted elsewhere"])
    else:
        fit = Fit("check", list(cls.reasons))

    floor = _usd_floor(prefs)
    pay = usd_range(job.compensation)
    if floor and pay:
        low, high = pay
        if high < floor:
            fit.tier = "fails"
            reasons.append(
                f"stated pay tops out at ${high / 1000:.0f}k, under your ${floor / 1000:.0f}k floor"
            )
        elif low >= floor:
            reasons.append("stated range clears your floor (it may be a US band)")
    if (
        job.source == "email"
        and not cls.seniority_match
        and fit.tier in ("priority-1", "priority-2")
    ):
        # Alerts bypass the title filters, so without this a junior title
        # outranks every senior role found on a company board.
        fit.tier = "check"
        reasons.append("alert title has no seniority word — check the level")
    low_terms = (prefs.get("roles") or {}).get("low_priority_titles") or []
    hits = [t for t in low_terms if re.search(rf"\b{re.escape(t)}\b", job.title or "", re.I)]
    if hits and fit.tier in ("priority-1", "priority-2", "check"):
        fit.tier = "low"
        reasons.append(f"title matches your low-priority list ({hits[0]})")
    stale_after = (prefs.get("postings") or {}).get("stale_after_days")
    age = job.age_days(now)
    if stale_after and age is not None and age > stale_after and job.source != "email":
        # A req open for months is usually evergreen, a pipeline, or already
        # filled in all but name. Rank it one step down; still listed.
        demote = {"priority-1": "priority-2", "priority-2": "check", "check": "low"}
        if fit.tier in demote:
            fit.tier = demote[fit.tier]
            reasons.append(f"open {age} days (over {stale_after}) — ranked one step down")
    if cls.is_talent_pool:
        reasons.append("looks like a talent pool")
    fit.reasons.extend(reasons)
    return fit
