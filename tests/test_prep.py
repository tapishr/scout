"""scout prep: URL routing, experience extraction and the brief. No network."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from scout.config import ConfigError
from scout.models import Job
from scout.prep import experience_asks, parse_ref, render_brief


@pytest.mark.parametrize(
    "url, org, expected",
    [
        (
            "https://jobs.ashbyhq.com/acme-labs/ec72-77f7",
            None,
            ("ashby", "acme-labs", "ec72-77f7"),
        ),
        ("https://jobs.lever.co/initech/6ed7-6ce8", None, ("lever", "initech", "6ed7-6ce8")),
        (
            "https://job-boards.greenhouse.io/globex/jobs/1111111",
            None,
            ("greenhouse", "globex", "1111111"),
        ),
        (
            "https://boards.greenhouse.io/hooli/jobs/2222222?x=1",
            None,
            ("greenhouse", "hooli", "2222222"),
        ),
        (
            "https://www.umbrella.com/careers/positions/1?gh_jid=3333333",
            None,
            ("greenhouse", "umbrella", "3333333"),
        ),
        ("https://jobs.stark.co/jobs?gh_jid=4444444", None, ("greenhouse", "stark", "4444444")),
        ("https://example.com/careers?gh_jid=42", "acme", ("greenhouse", "acme", "42")),
    ],
)
def test_parse_ref(url, org, expected):
    ref = parse_ref(url, org)
    assert (ref.ats, ref.org, ref.job_id) == expected


def test_parse_ref_rejects_unknown_board():
    with pytest.raises(ConfigError, match="--text"):
        parse_ref("https://www.linkedin.com/jobs/view/123")


def test_experience_asks():
    text = (
        "About us. You have at least 8+ years of experience in software engineering. "
        "Bonus: 2-3 years with Go. Nothing else here."
    )
    asks = experience_asks(text)
    assert asks[0].startswith("You have at least 8+ years")
    assert any("2-3 years with Go" in a for a in asks)


def test_brief_has_the_deciding_facts(config, tmp_path):
    job = Job(
        source="greenhouse",
        org="acme",
        external_id="1",
        title="Staff Engineer",
        company="Acme",
        url="https://x/1",
        locations=["Remote - India"],
        compensation="$150K – $200K",
        posted_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
    )
    prefs = {
        "home": {"city": "Mumbai"},
        "work_arrangements": [{"kind": "remote", "priority": 1}],
        "compensation": {
            "bands": [{"employer_based": "outside-home-country", "min": 100000, "currency": "USD"}]
        },
    }
    brief = render_brief(
        app_id="acme-staff-engineer",
        folder=tmp_path,
        job=job,
        facts={"Employment type": "FullTime"},
        description="We want 10+ years of backend experience.",
        board=[("SRE", "Remote - India"), ("PM", "London")],
        config=config,
        prefs=prefs,
        history=["rejected — Engineer (2026-10-01)"],
        research=tmp_path / "research" / "acme.md",
    )
    assert "Preference tier: **priority-1**" in brief
    assert "10+ years of backend experience" in brief
    assert "2 total, 1 listing India" in brief
    assert "rejected — Engineer" in brief
    assert "none yet" in brief
