"""``scout prep``: the mechanical half of evaluating one posting.

Fetching the posting, registering it, checking history at the company, listing
the company's other openings, reading stated pay and applying the preference
tiers are all deterministic. Doing them here instead of in an LLM session
saves most of an evaluation's tokens and makes the facts reproducible. The
output is a short ``brief.md`` that a fresh agent reads instead of re-deriving
any of it. Judgement — pay research, skills match, tailoring — stays with the
agent (see .claude/skills/evaluate-job/SKILL.md).

Supported: Ashby, Greenhouse and Lever URLs, plus ``--text`` for postings with
no fetchable source (LinkedIn), which are registered and briefed without
fetching anything.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .config import Config, ConfigError
from .fetchers._util import strip_html
from .filters import classify
from .fit import assess, usd_range
from .http import PoliteClient
from .models import Job, ScoutedJob
from .private import Tracker, private_dir, slugify

RESEARCH_DIR = "research"

_ASHBY_BOARD = "https://api.ashbyhq.com/posting-api/job-board/{org}?includeCompensation=true"
_GH_LIST = "https://boards-api.greenhouse.io/v1/boards/{org}/jobs"
_GH_DETAIL = "https://boards-api.greenhouse.io/v1/boards/{org}/jobs/{id}?pay_transparency=true"
_LEVER_ONE = "https://api.lever.co/v0/postings/{org}/{id}?mode=json"
_LEVER_LIST = "https://api.lever.co/v0/postings/{org}?mode=json"

_INDIA = re.compile(r"\bindia\b|mumbai|bengaluru|bangalore|hyderabad|pune|gurugram|delhi", re.I)
_YEARS = re.compile(r"[^.\n]*\b\d{1,2}\s*\+?\s*(?:-|–|to)?\s*\d{0,2}\+?\s*years?\b[^.\n]*", re.I)


@dataclass
class JobRef:
    ats: str  # ashby | greenhouse | lever
    org: str
    job_id: str


def parse_ref(url: str, org: str | None = None) -> JobRef:
    """Work out which ATS a posting URL belongs to.

    Company career pages that embed Greenhouse (``?gh_jid=``) don't carry the
    board slug, so it is guessed from the domain (``databricks.com`` →
    ``databricks``) unless ``org`` is given.
    """
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower()
    parts = [p for p in parsed.path.split("/") if p]
    query = parse_qs(parsed.query)

    if host.endswith("ashbyhq.com") and len(parts) >= 2:
        return JobRef("ashby", org or parts[0], parts[1])
    if host.endswith("lever.co") and len(parts) >= 2:
        return JobRef("lever", org or parts[0], parts[1])
    if "greenhouse.io" in host:
        if "jobs" in parts:
            i = parts.index("jobs")
            if i + 1 < len(parts):
                board = parts[i - 1] if i >= 1 and parts[i - 1] not in ("v1", "boards") else ""
                return JobRef("greenhouse", org or board, parts[i + 1])
        if "gh_jid" in query and org:
            return JobRef("greenhouse", org, query["gh_jid"][0])
    if "gh_jid" in query:
        labels = [x for x in host.split(".") if x not in ("www", "jobs", "careers", "boards")]
        guess = org or (labels[-2] if len(labels) >= 2 else labels[0])
        return JobRef("greenhouse", guess, query["gh_jid"][0])
    raise ConfigError(
        f"can't tell which job board {url!r} is on — pass --org, or use --text for pasted postings"
    )


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #


@dataclass
class Fetched:
    job: Job
    facts: dict[str, str]
    description: str
    board: list[tuple[str, str]]  # other openings: (title, location)


def _ashby(client: PoliteClient, ref: JobRef) -> Fetched:
    from .fetchers import ashby

    payload = client.get_json(_ASHBY_BOARD.format(org=ref.org)) or {}
    items = payload.get("jobs") or []
    item = next((j for j in items if j.get("id") == ref.job_id), None)
    if item is None:
        raise ConfigError(f"posting {ref.job_id} is not on the {ref.org} Ashby board (pulled?)")
    job = ashby.parse({"jobs": [item]}, ref.org)[0]
    job.company = ref.org
    facts = {
        "Employment type": item.get("employmentType") or "not stated",
        "Workplace": item.get("workplaceType") or ("Remote" if item.get("isRemote") else "?"),
        "Department / team": " / ".join(x for x in (item.get("department"), item.get("team")) if x),
    }
    board = [(j.get("title", ""), j.get("location", "")) for j in items if j is not item]
    return Fetched(job, facts, item.get("descriptionPlain") or "", board)


def _greenhouse(client: PoliteClient, ref: JobRef) -> Fetched:
    from .fetchers import greenhouse

    detail = client.get_json(_GH_DETAIL.format(org=ref.org, id=ref.job_id))
    if not detail:
        raise ConfigError(f"Greenhouse board {ref.org!r} has no job {ref.job_id} — try --org")
    job = greenhouse.parse({"jobs": [detail]}, ref.org)[0]
    ranges = detail.get("pay_input_ranges") or []
    if ranges:
        r = ranges[0]
        low, high = r.get("min_cents", 0) // 100, r.get("max_cents", 0) // 100
        amount = f"{low:,}" if low == high else f"{low:,}–{high:,}"
        label = (r.get("title") or "stated range").rstrip(": ")
        job.compensation = f"{r.get('currency_type', '')} {amount} ({label})"

    meta = {m.get("name"): m.get("value") for m in detail.get("metadata") or [] if m.get("name")}
    # Greenhouse metadata mixes posting facts with recruiting-ops fields
    # (sourcer counters, hiring-manager ids) that would only add noise.
    noise = re.compile(r"\bid\b|counter|custom|mule|\(wd\)|requisition|hm ", re.I)
    facts = {k: str(v) for k, v in meta.items() if v not in (None, "", []) and not noise.search(k)}
    listing = client.get_json(_GH_LIST.format(org=ref.org)) or {}
    board = [
        (j.get("title", ""), (j.get("location") or {}).get("name", ""))
        for j in listing.get("jobs") or []
        if str(j.get("id")) != ref.job_id
    ]
    description = strip_html(html.unescape(detail.get("content") or ""), limit=50000)
    return Fetched(job, facts, description, board)


def _lever(client: PoliteClient, ref: JobRef) -> Fetched:
    item = client.get_json(_LEVER_ONE.format(org=ref.org, id=ref.job_id))
    if not item:
        raise ConfigError(f"Lever posting {ref.org}/{ref.job_id} not found (pulled?)")
    cats = item.get("categories") or {}
    locations = cats.get("allLocations") or ([cats["location"]] if cats.get("location") else [])
    salary = item.get("salaryRange") or {}
    comp = None
    if salary.get("min"):
        comp = f"{salary.get('currency', '')} {salary['min']:,}–{salary.get('max', 0):,}"
    job = Job(
        source="lever",
        org=ref.org,
        external_id=ref.job_id,
        title=item.get("text") or "",
        company=ref.org,
        url=item.get("hostedUrl") or "",
        apply_url=item.get("applyUrl") or item.get("hostedUrl") or "",
        locations=locations,
        remote_flag=(item.get("workplaceType") == "remote") or None,
        compensation=comp,
        posted_at=datetime.fromtimestamp(item["createdAt"] / 1000, tz=timezone.utc)
        if item.get("createdAt")
        else None,
    )
    sections = [item.get("descriptionPlain") or ""]
    for block in item.get("lists") or []:
        body = strip_html(block.get("content", ""), limit=50000)
        sections.append(f"{block.get('text', '')}\n{body}")
    sections.append(item.get("additionalPlain") or "")
    facts = {
        "Employment type": cats.get("commitment") or "not stated",
        "Workplace": item.get("workplaceType") or "?",
        "Team": cats.get("team") or "",
    }
    listing = client.get_json(_LEVER_LIST.format(org=ref.org)) or []
    board = [
        (j.get("text", ""), (j.get("categories") or {}).get("location", ""))
        for j in listing
        if j.get("id") != ref.job_id
    ]
    return Fetched(job, facts, "\n\n".join(s for s in sections if s), board)


FETCHERS = {"ashby": _ashby, "greenhouse": _greenhouse, "lever": _lever}


# --------------------------------------------------------------------------- #
# Brief
# --------------------------------------------------------------------------- #


def experience_asks(description: str, limit: int = 8) -> list[str]:
    """Sentences stating years of experience — the bar most verdicts turn on."""
    seen, out = set(), []
    for match in _YEARS.finditer(description):
        line = " ".join(match.group(0).split()).strip(" -•*")
        if 15 < len(line) < 300 and line.lower() not in seen:
            seen.add(line.lower())
            out.append(line)
        if len(out) >= limit:
            break
    return out


def research_file(home: Path, org: str) -> Path:
    return home / RESEARCH_DIR / f"{slugify(org)}.md"


def company_history(tracker: Tracker, company: str, org: str, url: str) -> list[str]:
    keys = {slugify(company), slugify(org)}
    lines = []
    for app in tracker.load():
        if app.url == url:
            continue
        if slugify(app.company) in keys:
            note = f" — {app.notes}" if app.notes else ""
            lines.append(f"{app.status} — {app.role} ({app.updated}){note}")
    return lines


def render_brief(
    *,
    app_id: str,
    folder: Path,
    job: Job,
    facts: dict[str, str],
    description: str,
    board: list[tuple[str, str]],
    config: Config,
    prefs: dict[str, Any] | None,
    history: list[str],
    research: Path,
) -> str:
    scouted = ScoutedJob(job=job, classification=classify(job, config))
    out = [
        f"# Brief — {job.title} · {job.company}",
        "",
        f"Tracker id `{app_id}` · folder `{folder}` · generated {date.today().isoformat()} by "
        "`scout prep`. Facts below are read from the posting; verify anything that decides "
        "the verdict.",
        "",
        "## From the posting",
        f"- Location: {', '.join(job.locations) or 'not stated'}"
        + (f" · remote flag: {job.remote_flag}" if job.remote_flag is not None else ""),
        f"- Pay stated: {job.compensation or 'none'}",
        f"- Posted: {job.posted_at.date() if job.posted_at else 'unknown'}"
        + (f" ({job.age_days()} days ago)" if job.posted_at else ""),
    ]
    out += [f"- {k}: {v}" for k, v in facts.items() if v]
    asks = experience_asks(description)
    if asks:
        out += ["", "**Experience asked for** (verbatim):"] + [f"- {a}" for a in asks]

    out += ["", "## Automatic pre-check"]
    cls = scouted.classification
    out.append(f"- Title filters / India bucket: {cls.bucket.value} — {'; '.join(cls.reasons)}")
    if prefs:
        fit = assess(scouted, prefs, list(config.geography.india_office_cities))
        out.append(f"- Preference tier: **{fit.tier}** — {'; '.join(fit.reasons)}")
    pay = usd_range(job.compensation)
    if pay:
        out.append(f"- Stated USD range parsed as ${pay[0]:,.0f}–${pay[1]:,.0f}")

    out += ["", "## Company"]
    out.append(
        "- Your history here: " + ("; ".join(history) if history else "nothing in the tracker")
    )
    india = [(t, loc) for t, loc in board if _INDIA.search(loc or "")]
    out.append(f"- Other open roles: {len(board)} total, {len(india)} listing India")
    for title, loc in india[:12]:
        out.append(f"  - {title} — {loc}")
    if research.exists():
        updated = datetime.fromtimestamp(research.stat().st_mtime).date()
        out.append(f"- Research cache: `{research}` (updated {updated}) — read it before searching")
    else:
        out.append(f"- Research cache: none yet — write `{research}` after researching")

    out += [
        "",
        "## Left for judgement",
        "- Pay research (SKILL.md step 2a) unless the cache already answers it",
        "- Role type (engineering / post-sales / pre-sales) and required years vs dealbreakers",
        "- Skills match against profile.md; verdict; materials if strong/good/weak",
        "",
    ]
    return "\n".join(out)


def write_posting(folder: Path, job: Job, facts: dict[str, str], description: str) -> Path:
    path = folder / "posting.md"
    lines = [
        f"# {job.title} — {job.company}",
        "",
        f"- URL: {job.url}",
        f"- Apply: {job.apply_url}",
        f"- Location (verbatim): {', '.join(job.locations) or 'not stated'}",
        f"- Pay text: {job.compensation or 'none'}",
        f"- Posted: {job.posted_at.isoformat() if job.posted_at else 'unknown'}",
    ]
    lines += [f"- {k}: {v}" for k, v in facts.items() if v]
    lines += [f"- Fetched: {date.today().isoformat()} by scout prep", "", "## Description", ""]
    lines.append(description.strip())
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def prep(
    config: Config,
    prefs: dict[str, Any] | None,
    *,
    url: str | None = None,
    org: str | None = None,
    text_file: str | None = None,
    company: str | None = None,
    role: str | None = None,
    client: PoliteClient | None = None,
) -> tuple[str, Path]:
    """Fetch, register and brief one posting. Returns (tracker id, folder)."""
    home = private_dir()
    tracker = Tracker(home)

    if text_file:
        if not (company and role):
            raise ConfigError("--text needs --company and --role")
        description = Path(text_file).expanduser().read_text(encoding="utf-8")
        job = Job(
            source="pasted",
            org=slugify(company),
            external_id="",
            title=role,
            company=company,
            url=url or "",
        )
        facts: dict[str, str] = {"Source": "pasted text (no fetch)"}
        board: list[tuple[str, str]] = []
    else:
        if not url:
            raise ConfigError("give a posting URL, or --text with --company and --role")
        ref = parse_ref(url, org)
        fetched = FETCHERS[ref.ats](client or PoliteClient(config.http), ref)
        job, facts, description, board = (
            fetched.job,
            fetched.facts,
            fetched.description,
            fetched.board,
        )
        job.url = job.url or url
        if company:
            job.company = company

    existing = next((a for a in tracker.load() if job.url and a.url == job.url), None)
    app = existing or tracker.add(job.company, role or job.title, job.url)
    folder = tracker.folder(app)
    folder.mkdir(parents=True, exist_ok=True)
    write_posting(folder, job, facts, description)
    brief = render_brief(
        app_id=app.id,
        folder=folder,
        job=job,
        facts=facts,
        description=description,
        board=board,
        config=config,
        prefs=prefs,
        history=company_history(tracker, job.company, job.org, job.url),
        research=research_file(home, job.org or job.company),
    )
    (folder / "brief.md").write_text(brief, encoding="utf-8")
    (folder / "brief.md").chmod(0o600)
    return app.id, folder
