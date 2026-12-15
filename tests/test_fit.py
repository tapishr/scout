"""Preference tiers: ranking against preferences.yaml, never filtering."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from scout.digest import render
from scout.filters import classify
from scout.fit import assess, usd_range
from scout.models import Bucket, DiffResult, Job, ScoutedJob

PREFS = {
    "home": {"city": "Mumbai"},
    "work_arrangements": [
        {"kind": "remote", "priority": 1},
        {"kind": "onsite", "cities": ["Mumbai"], "priority": 1},
        {"kind": "hybrid", "cities": ["Mumbai"], "priority": 1},
        {"kind": "travel", "cities": ["Bengaluru", "Hyderabad"], "priority": 2},
        {"kind": "hybrid", "cities": ["Bengaluru", "Hyderabad"], "priority": 2},
        {"kind": "onsite", "cities": ["Bengaluru", "Hyderabad"], "priority": 3},
        {"kind": "hybrid", "cities": ["any"], "priority": "reject"},
        {"kind": "onsite", "cities": ["any"], "priority": "reject"},
    ],
    "compensation": {
        "bands": [{"employer_based": "outside-home-country", "min": 100000, "currency": "USD"}]
    },
}


def _job(title="Senior Software Engineer", locations=(), source="ashby", **kw) -> Job:
    return Job(
        source=source,
        org="acme",
        external_id=title + "|".join(locations),
        title=title,
        company="Acme",
        url="https://x",
        locations=list(locations),
        **kw,
    )


def _fit(config, job):
    scouted = ScoutedJob(job=job, classification=classify(job, config))
    return assess(scouted, PREFS, list(config.geography.india_office_cities))


@pytest.mark.parametrize(
    "locations, remote, tier",
    [
        (["Remote, India"], None, "priority-1"),
        (["Mumbai, India"], None, "priority-1"),
        (["Bangalore, India"], None, "priority-2"),  # hybrid there is priority 2
        (["Hyderabad (On-site)"], None, "priority-2"),  # on-site there is priority 3
        (["Gurugram"], None, "fails"),
        (["Remote"], None, "check"),
        (["Remote, United States"], True, "unlikely"),
    ],
)
def test_arrangement_tiers(config, locations, remote, tier):
    assert _fit(config, _job(locations=locations, remote_flag=remote)).tier == tier


def test_low_priority_titles_demoted_not_dropped(config):
    prefs = {**PREFS, "roles": {"low_priority_titles": ["solutions architect"]}}
    job = _job(title="Senior Solutions Architect", locations=["Mumbai, India"])
    scouted = ScoutedJob(job=job, classification=classify(job, config))
    fit = assess(scouted, prefs, list(config.geography.india_office_cities))
    assert fit.tier == "low" and "low-priority list" in fit.reasons[-1]


def test_stale_posting_ranked_one_step_down(config):
    prefs = {**PREFS, "postings": {"stale_after_days": 90}}
    now = datetime(2026, 11, 28, tzinfo=timezone.utc)
    old = _job(locations=["Remote, India"], posted_at=datetime(2026, 7, 1, tzinfo=timezone.utc))
    fresh = _job(locations=["Remote, India"], posted_at=datetime(2026, 11, 1, tzinfo=timezone.utc))
    cities = list(config.geography.india_office_cities)
    stale_fit = assess(ScoutedJob(old, classify(old, config)), prefs, cities, now)
    assert stale_fit.tier == "priority-2" and "open 150 days" in stale_fit.reasons[-1]
    assert assess(ScoutedJob(fresh, classify(fresh, config)), prefs, cities, now).tier == (
        "priority-1"
    )


def test_stated_mode_outside_preferences_fails(config):
    prefs = {
        **PREFS,
        "work_arrangements": [
            {"kind": "remote", "priority": 1},
            {"kind": "hybrid", "cities": ["Bengaluru"], "priority": 2},
            {"kind": "onsite", "cities": ["any"], "priority": "reject"},
        ],
    }
    job = _job(locations=["Bengaluru (On-site)"])
    scouted = ScoutedJob(job=job, classification=classify(job, config))
    fit = assess(scouted, prefs, list(config.geography.india_office_cities))
    assert fit.tier == "fails" and "onsite" in fit.reasons[0]


def test_stated_pay_below_floor_fails(config):
    fit = _fit(config, _job(locations=["Remote, India"], compensation="$60K – $90K"))
    assert fit.tier == "fails" and "under your $100k floor" in fit.reasons[-1]


def test_stated_pay_above_floor_noted(config):
    fit = _fit(config, _job(locations=["Remote, India"], compensation="$153K – $210.5K • Equity"))
    assert fit.tier == "priority-1" and "clears your floor" in fit.reasons[-1]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("$153K – $210.5K • Offers Equity", (153000.0, 210500.0)),
        ("$120,000 - $150,000", (120000.0, 150000.0)),
        ("$50/hr", None),
        ("Competitive", None),
        (None, None),
    ],
)
def test_usd_range(text, expected):
    assert usd_range(text) == expected


def test_alert_email_bypasses_title_filters(config):
    job = _job(title="AI Platform Engineer", source="email")
    cls = classify(job, config)
    assert cls.bucket is Bucket.SUSPICIOUS
    assert _fit(config, job).tier == "check"


def test_alert_email_without_seniority_is_check_not_top(config):
    job = _job(title="Software Engineer", source="email", locations=["India (Remote)"])
    fit = _fit(config, job)
    assert fit.tier == "check" and "seniority" in fit.reasons[-1]
    senior = _job(title="Senior AI Engineer", source="email", locations=["India (Remote)"])
    assert _fit(config, senior).tier == "priority-1"


def test_alert_email_still_honours_title_exclusions(config):
    assert classify(_job(title="Senior Sales Engineer", source="email"), config).bucket is (
        Bucket.EXCLUDED
    )


def test_digest_groups_by_fit_and_prints_failures(config):
    jobs = [
        _job(title="Senior Backend Engineer", locations=["Remote, India"]),
        _job(title="Staff Engineer", locations=["Gurugram"]),
    ]
    scouted = [ScoutedJob(job=j, classification=classify(j, config)) for j in jobs]
    text = render(
        DiffResult(new=scouted),
        config,
        sources_ok=["ashby"],
        sources_failed={},
        total_matched=2,
        prefs=PREFS,
        now=datetime(2026, 11, 26, tzinfo=timezone.utc),
    )
    assert "## Top priority for you (1)" in text
    assert "## Fails your preferences (1)" in text
    assert "Staff Engineer — Acme" in text  # failed, but still printed
    assert "Needs a human look" not in text
