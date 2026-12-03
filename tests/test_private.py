"""Private files: preferences validation, the tracker, and pulled-application flags."""

from __future__ import annotations

import shutil
from datetime import datetime, timezone

import pytest
import yaml

from conftest import REPO_ROOT
from scout.config import ConfigError
from scout.digest import render
from scout.models import DiffResult, Job
from scout.pdf import count_pages
from scout.private import (
    Tracker,
    load_preferences,
    private_dir,
    slugify,
    tracked_urls,
    unset_preferences,
    validate_preferences,
)


@pytest.fixture
def home(tmp_path):
    return tmp_path / "scout-home"


def test_private_dir_honours_env(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_HOME", str(tmp_path))
    assert private_dir() == tmp_path


def test_shipped_template_is_valid(home):
    home.mkdir()
    shutil.copy(REPO_ROOT / "preferences.example.yaml", home / "preferences.yaml")
    prefs = load_preferences(home)
    assert prefs["work_arrangements"][0]["kind"] == "remote"
    # The template deliberately leaves the home-country floor unset.
    assert unset_preferences(prefs) == ["compensation.bands[1].min (home-country)"]


def test_malformed_preferences_is_a_config_error(home):
    home.mkdir()
    (home / "preferences.yaml").write_text("roles:\n  - a\n  b: c: d\n")
    with pytest.raises(ConfigError, match="not valid YAML"):
        load_preferences(home)


def test_missing_preferences_names_the_path(home):
    with pytest.raises(ConfigError, match="preferences.example.yaml"):
        load_preferences(home)


@pytest.mark.parametrize(
    "rules, message",
    [
        ([], "non-empty"),
        ([{"kind": "office", "priority": 1}], "kind"),
        ([{"kind": "remote", "priority": 0}], "priority"),
        ([{"kind": "remote", "priority": "maybe"}], "priority"),
    ],
)
def test_bad_arrangements_rejected(rules, message):
    with pytest.raises(ConfigError, match=message):
        validate_preferences({"work_arrangements": rules})


def test_non_numeric_pay_floor_rejected():
    with pytest.raises(ConfigError, match="min"):
        validate_preferences(
            {
                "work_arrangements": [{"kind": "remote", "priority": 1}],
                "compensation": {"bands": [{"min": "100k"}]},
            }
        )


def test_non_numeric_contract_exception_rejected():
    with pytest.raises(ConfigError, match="contract_exception.min_total"):
        validate_preferences(
            {
                "work_arrangements": [{"kind": "remote", "priority": 1}],
                "employment": {"contract_exception": {"min_total": "200k"}},
            }
        )


def test_slugify():
    assert slugify("Acme, Inc.", "Staff Engineer (AI)") == "acme-inc-staff-engineer-ai"


def test_tracker_roundtrip_and_unique_ids(home):
    tracker = Tracker(home)
    first = tracker.add("Acme", "Staff Engineer", "https://x/1")
    second = tracker.add("Acme", "Staff Engineer", "https://x/2")
    assert (first.id, second.id) == ("acme-staff-engineer", "acme-staff-engineer-2")
    assert [a.id for a in Tracker(home).load()] == [first.id, second.id]
    assert oct(tracker.path.stat().st_mode & 0o777) == "0o600"


def test_tracker_rejects_duplicate_url_and_bad_status(home):
    tracker = Tracker(home)
    tracker.add("Acme", "Engineer", "https://x/1")
    with pytest.raises(ConfigError, match="already tracked"):
        tracker.add("Other", "Role", "https://x/1")
    with pytest.raises(ConfigError, match="status"):
        tracker.update("acme-engineer", status="ghosted")
    with pytest.raises(ConfigError, match="no application"):
        tracker.update("nope", status="applied")


def test_tracked_urls_only_live_statuses(home):
    tracker = Tracker(home)
    tracker.add("A", "R", "https://a", status="applied")
    tracker.add("B", "R", "https://b", status="drafted")
    tracker.add("C", "R", "https://c", status="interviewing")
    assert set(tracked_urls(home)) == {"https://a", "https://c"}


def test_tracked_urls_survives_garbage(home):
    home.mkdir()
    (home / "applications.yaml").write_text("applications: [1, 2")
    assert tracked_urls(home) == {}


def test_hand_edited_tracker_tolerates_unknown_keys(home):
    home.mkdir()
    (home / "applications.yaml").write_text(
        yaml.safe_dump({"applications": [{"id": "x", "company": "C", "role": "R", "extra": 1}]})
    )
    assert Tracker(home).load()[0].id == "x"


def test_digest_flags_disappeared_application(config, home):
    tracker = Tracker(home)
    tracker.add("Acme", "Staff Engineer", "https://jobs/acme/1", status="applied")
    gone = Job(
        source="ashby",
        org="acme",
        external_id="1",
        title="Staff Engineer",
        company="Acme",
        url="https://jobs/acme/1",
    )
    other = Job(
        source="ashby", org="acme", external_id="2", title="Other", company="Acme", url="https://z"
    )
    result = DiffResult(new=[], disappeared=[gone, other])
    text = render(
        result,
        config,
        sources_ok=["ashby"],
        sources_failed={},
        total_matched=0,
        applied_urls=tracked_urls(home),
        now=datetime(2026, 11, 26, tzinfo=timezone.utc),
    )
    flagged = [line for line in text.splitlines() if "⚠" in line]
    assert len(flagged) == 1 and "Staff Engineer" in flagged[0]


def test_count_pages():
    pdf = b"<< /Type /Pages /Kids [1 0 R 2 0 R] >> << /Type /Page >> << /Type/Page >>"
    assert count_pages(pdf) == 2


def test_application_checks(home):
    from scout.private import application_checks

    tracker = Tracker(home)
    tracker.add("Acme", "Staff", "https://jobs.ashbyhq.com/acme/aaa", status="applied")
    tracker.add("Acme", "Lead", "https://jobs.ashbyhq.com/acme/bbb", status="applied")
    tracker.add("Initech", "SWE", "https://www.linkedin.com/jobs/view/1/", status="applied")
    tracker.add("Acme", "Old", "https://jobs.ashbyhq.com/acme/ccc", status="rejected")
    checks = dict(
        (a.role, s)
        for a, s in application_checks(
            tracker.load(), {("ashby", "acme", "aaa")}, {"ashby": {"Acme"}}, ["ashby"]
        )
    )
    assert checks["Staff"] == "still listed"
    assert checks["Lead"].startswith("⚠ no longer listed")
    assert "can't check" in checks["SWE"]
    assert "Old" not in checks  # only live applications are checked


def test_update_notes_only_keeps_status(home):
    tracker = Tracker(home)
    tracker.add("Acme", "Engineer", "https://x/1", status="applied")
    app = tracker.update("acme-engineer", status=None, notes="pinged recruiter")
    assert (app.status, app.notes) == ("applied", "pinged recruiter")
