# PROGRESS.md — append-only work log

Chronological record of what was done, what worked, what failed, and open questions.
Newest entries at the bottom. For the *current state of truth*, read `CONTEXT.md`.

---

## 2026-10-14 — Session 1 (Claude Opus 5)

### Setup
- Working dir: `/private/tmp/claude-501/-Users-apple-Code/6c736129-54d4-46aa-a13f-f3b9f9d208d3/scratchpad/scout`
- Confirmed **not** touching `~/Code/job-hunt` or `~/Code/kavi`.
- Python 3.12.9, `requests` 2.33.1 already installed — no install needed.
- `gh auth status` confirms the documented credential problem up front:
  logged in as **`tapishr-kpro`** (not `tapishr`), token scopes
  `admin:public_key, gist, read:org, repo`, git protocol ssh.
  Plan per instructions: build + commit locally, attempt push **once**, stop on failure.

### Wrote CONTEXT.md first, before any code
Per the process requirement. Contains purpose, the verified API facts, design
decisions with rationale (three buckets, JSON-over-SQLite, config-driven, politeness),
build state, and a "PICK UP HERE" section.

## 2026-10-15 — email-alert source added (main session)

Added `fetchers/email_alerts.py` (211 lines) reading Indeed and LinkedIn job-alert
mail over IMAP, after confirming neither site may be crawled: Indeed's robots.txt
has `Disallow: /jobs/IN/` under `User-agent: *` plus `Disallow: /*?rss` (and the RSS
endpoint 403s); LinkedIn UA §8.2 forbids automated access. Reading alert mail the
user asked for sidesteps both — first-party data, no bot detection, nothing to
repair when a page template changes.

Two real bugs found by the tests, both fixed:
- A missing or malformed `Date:` header raised `ValueError` out of
  `parsedate_to_datetime` and lost the entire email. Now costs the age, not the post.
- `_text()` collapsed every whitespace run, erasing the block boundary that company
  and location extraction depends on — alerts render them as adjacent `<div>`s.
  Added `_blocks()`, which marks block-level ends before tags are stripped.

Disabled by default in config. 107 tests passing, ruff clean.

### Still open
- The `suspicious` bucket is ~444 of 450 on a live run. All of it comes from the
  five aggregators; every genuinely useful hit so far came from the ATS sources and
  Atlassian's endpoint. Tune aggregator filtering before adding any new source.
- Not pushed: this machine's SSH key is `tapishr-kpro`, which cannot create or push
  to repos under `tapishr`. Needs a PAT with `repo` scope in `gh_token=` in ~/Code/.env.

## 2026-11-26 — application assist

Operator asked to move from "find" to "find and prepare". Added private
preferences (template committed, real file in ~/.config/scout), a profile/bullet
bank built from 21 tailored resumes, an application tracker with `scout apps`,
`scout pdf` (headless Chrome), the evaluate-job skill, and a digest flag for
pulled requisitions he applied to. Submission stays manual. 16 new tests.

Pre-existing: `test_fetchers.py::TestFailureIsolation::test_one_dead_source_does_not_kill_the_run`
fails on main too and takes ~100s — the email source is `enabled: true` in
config.yaml, so the test reaches for IMAP. Not fixed here.

## 2026-11-26 — preference tiers and wider coverage

- `fit.py`: the digest ranks by private preferences (tiers above). 16 tests.
- Email alerts no longer dropped for lacking a seniority word. The first live run
  had filtered out all 11, including one the operator then applied to.
- 21 boards added, each verified 200 with India/global listings (Ashby: openai,
  cursor, cognition, notion, railway, oyster, redis, writer, deepgram; Greenhouse:
  anthropic, databricks, stripe, okta, datadog, gleanwork, twilio, coinbase,
  airbnb, samsara, newrelic, figma). browserbase dropped (404).
- excluding_regions gained "us", US states/metros and more countries: "Remote -
  US" and "Remote - California" were reading as country-less remote and crowding
  the check-eligibility tier (192 → 170, most of the rest are genuinely unclear).

## 2026-11-27 — cheaper evaluations

Evaluations were costing ~300k tokens each. Nearly all of it was the fork
subagents copying the parent conversation, not the work itself. Added
`scout prep` (prep.py, 10 tests) to do the deterministic half: ATS fetch,
registration, company history, other India roles, experience lines, preference
tier. Added a per-company research cache. The skill now runs evaluations as
fresh agents with a short brief. Greenhouse descriptions arrive HTML-escaped:
unescape before strip_html, and pass a large limit, since strip_html defaults
to 2,000 characters.
