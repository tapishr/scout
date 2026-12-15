"""Lever fetcher: parsing and org iteration. No network."""

from __future__ import annotations

from conftest import StubClient, load_fixture
from scout.fetchers import lever


class TestLever:
    def test_parses_remote_location_and_dates(self):
        jobs = lever.parse(load_fixture("lever_postings.json"), "acme")
        assert [j.title for j in jobs] == [
            "Staff Software Engineer, Platform - India",
            "Senior Engineer",
        ]
        first, second = jobs
        assert first.source == "lever" and first.org == "acme"
        assert first.locations == ["Bangalore, India - Remote"] and first.remote_flag is True
        assert first.posted_at is not None and first.department == "Software Engineering"
        assert second.remote_flag is False
        assert second.compensation == "$160,000 – $215,000 (per year salary)"

    def test_non_list_payload_is_handled(self):
        assert lever.parse({"error": "not found"}, "acme") == []

    def test_fetch_walks_every_configured_org(self, config):
        client = StubClient(default=load_fixture("lever_postings.json"))
        jobs = lever.fetch(client, config)
        assert len(client.calls) == len(config.source("lever")["orgs"])
        assert len(jobs) == 2 * len(config.source("lever")["orgs"])
