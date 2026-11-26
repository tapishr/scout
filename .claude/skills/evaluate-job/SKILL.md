---
name: evaluate-job
description: Evaluate one job posting against the operator's private preferences and profile, research the company and pay, and — if it fits — draft a tailored resume (PDF), cover letter and application answers, then track it. Use when the user pastes a job URL or posting text, says "evaluate this job", "does this fit", "tailor my resume for this", or "draft an application".
---

# Evaluate a job posting

The operator applies by hand. This skill does everything up to the submit button:
fit check, research, tailored materials, tracking. **Never submit an application,
never log in to a job site, never automate LinkedIn in any way** (see CONTEXT.md §1).

## Inputs and where things live

All personal data is in the private dir (`$SCOUT_HOME`, default `~/.config/scout/`),
never in this repo:

| File | Purpose |
|---|---|
| `preferences.yaml` | Work-arrangement rules, pay floors, role families, dealbreakers |
| `profile.md` | Bullet bank + resume angles. The only source of claims and numbers |
| `applications.yaml` | Tracker — use `scout apps`, don't hand-edit mid-run |
| `applications/<id>/` | Per-posting folder for everything this skill writes |

Read `preferences.yaml` and `profile.md` in full at the start of every evaluation.
Run `scout prefs` once; if it reports `unset:` values, mention them in the report.

## Steps

### 1. Capture the posting

- URL given: fetch the page (web-fetch). ATS pages (Ashby, Greenhouse, Lever,
  Workday) often have a JSON endpoint that's cleaner than the HTML — prefer it.
  LinkedIn URLs: do not fetch; ask the user to paste the text.
- Check the tracker first: `scout apps list`. If the URL or company+role is
  already there, say so and continue from its folder instead of duplicating.
  Match on **company** too: a `rejected` entry at the same company is a flag.
  Say when it was, whether the new role is a clearly different family or
  level, and that many companies have a re-apply cool-off. Check the company's
  stated policy if one is public. Applying again is the operator's call.
- `scout apps add "<Company>" "<Role>" --url <url>` → prints the folder.
- Save the posting verbatim to `<folder>/posting.md` (title, company, location
  text exactly as written, pay text, full description, URL, date fetched).

### 2. Research (cite every source)

Run the searches for this step and 2a **in parallel**: send independent web
searches and page fetches in one message rather than one at a time.

Answer each, with links; mark anything unverified as **unverified**:

- **Where is the employer / paying entity based?** Decides which pay band applies.
- **Work arrangement, read literally.** "Remote" with no country, "Remote (US)",
  "Remote – India" with a Bengaluru office listed, hybrid days, travel cadence.
  Look in the posting body, the ATS location fields, and the company's careers
  page for remote policy. Can they hire in India at all (Indian entity, EOR like
  Deel/Remote.com, contractor)? Past India-based remote hires are evidence.
  List the locations of the company's **other open reqs** too (for Ashby,
  `api.ashbyhq.com/posting-api/job-board/<org>?includeCompensation=true` returns
  the whole board). If none mention the operator's country, say so.
- **Pay** — always researched, even when the posting states a range (a US range
  on a role open to India often doesn't apply to India hires). See step 2a.
- **Employment type.** Full-time, contract, contract-to-hire; contract length and
  whether it's paid hourly, monthly or per engagement.
  Staffing and "talent network" companies (Toptal- or Turing-style) often
  hire as contractors even when the posting doesn't say so: check reviews and
  their other listings.
- **Working hours.** Required overlap with another time zone ("6h overlap with
  PST"). Convert it to the operator's local time and state the clock hours. Judge
  it against `working_hours` in preferences if set; otherwise flag it.
- **Screening questions.** LinkedIn "requirements added by the job poster" (e.g.
  "7+ years of React") act as filters. Answer them honestly from the profile in
  answers.md and say in fit.md if one will likely screen the operator out.
- **Company tier and health.** Stage, funding, headcount trend, recent layoffs —
  needed for `company_tiers` on India-based roles.
- **Requisition liveness.** Posting age, whether it's still on the ATS, talent-pool
  wording ("does not guarantee employment").

### 2a. Salary research

Goal: a defensible total-comp range for **this role, level and hiring location**,
in the band's currency, with every number cited.

Search in this order and record what each source gave (or that it had nothing):

1. **The posting itself**, plus pay-transparency ranges on other copies of the
   same req (US state law means a US copy often shows a range the India copy hides).
2. **Exact match** — same company, same title/level, same country:
   levels.fyi (best for big tech and well-funded startups; shows base/stock/bonus),
   Glassdoor, AmbitionBox (India), Blind threads, Wellfound (startups, often lists
   ranges), Payscale. Note sample size and recency.
3. **If no exact match, estimate** from what is available, and show the reasoning:
   - same company, adjacent level or adjacent role family (e.g. Senior SWE when the
     req is Senior Platform Engineer), adjusted for the level gap;
   - same company, same role, different country, adjusted with the company's own
     geo ratio if one is visible, else a typical India/US ratio and say so;
   - peer companies (same stage, funding, sector) for the same role and level;
   - the company's funding stage and headcount as a sanity bound (seed startups
     rarely pay big-tech cash).
4. **For remote roles at foreign employers**, find out whether they pay a global
   band or a location-adjusted one (handbook, careers page, Blind,
   Deel/Remote.com posts). This often decides whether the floor is met.

Write the result into fit.md as:

```
## Pay
Estimate: <low>–<high> <currency>/yr total (≈ <converted> in band currency)
Confidence: high (stated/exact match) | medium (adjacent data) | low (peer estimate)
| Source | Role / level / location | Figure | Date | Link |
Reasoning: <how the estimate was derived from the rows above>
```

Convert currencies at the current rate and state the rate and date.

### 3. Fit verdict

Write `<folder>/fit.md`:

```
# <Role> — <Company>
**Verdict: strong | good | weak | no**  ·  arrangement priority: 1 | 2 | reject

| Criterion | Posting says | Preference | Result |
|---|---|---|---|
| Arrangement | … | first matching work_arrangements rule | ✅/⚠️/❌ |
| Pay | … (estimate + confidence) | band floor | ✅/⚠️/❌ |
| Employment type | … | employment.types / contract_exception | ✅/⚠️/❌ |
| Working hours | required overlap → local clock hours | working_hours | ✅/⚠️/❌ |
| Employer tier (India roles) | … | company_tiers | … |
| Seniority / family | … | roles | … |
| Dealbreakers | … | | |

## Skills match
Must-haves from the posting → matching profile evidence, or the gap.

## Risks / open questions
Things to ask the recruiter (e.g. "is India eligible via EOR?").

## Sources
```

Rules:
- Match the arrangement against the **first** rule it satisfies, in file order.
- A `reject` arrangement or a dealbreaker → verdict `no`. Unknown is not reject:
  ambiguous geography → `weak` with the question to ask, never a silent `no`.
- Pay below floor → `no` if stated, `weak` if only estimated. An estimate whose
  range straddles the floor is `weak` with "confirm comp with recruiter" as the
  first open question.
- Employment type not in `employment.types` → `no`, **unless** it clears
  `employment.contract_exception`: total pay for the whole engagement ≥
  `min_total` and duration ≤ `max_duration_months`. Then judge it like any other
  role and say in the verdict that it passed only on the exception. Hourly or
  monthly contracts: compute the engagement total (hours × rate, or months × rate)
  and show the arithmetic. Contract-to-hire counts as contract until converted.
- `scout apps set <id> --fit <verdict>`.

If the verdict is `no`, stop here: `scout apps set <id> --status skipped`, report
why in 3–5 lines, and don't draft materials unless the user asks.

### 4. Tailored materials (verdict strong/good/weak)

- **Resume** → `<folder>/resume.html` from `templates/resume.html` in this repo.
  - Start from the closest angle in profile.md's "Resume angles" table.
  - Mirror the posting's vocabulary in the summary and skills, but every bullet
    must trace to profile.md. Rephrase, select, reorder; never invent a metric,
    employer, title, date or technology. If the posting wants something the
    profile lacks, list it as a gap in fit.md instead of claiming it.
  - Lead with the 2–3 bullets that answer the posting's top must-haves.
  - Page count from `materials.resume_pages`; `@page { size: letter }` for US
    employers.
  - `scout pdf <folder>/resume.html` and confirm the page count matches. If it
    spills, cut the weakest bullets, not the font size below 9pt.
  - Name the PDF `Resume-<First>-<Last>-<Company>.pdf` (copy/rename after render).
- **Cover letter** → `<folder>/cover-letter.md`, per `materials.cover_letter`
  (`when_requested` = only if the posting or form asks). ≤250 words, specific to
  the company, one concrete story from the profile.
- **Application answers** → `<folder>/answers.md`: likely form fields (work
  authorisation/location, notice period, expected comp, "why us", links) with
  drafted answers. For location questions answer truthfully from `home` in
  preferences.yaml (where the operator lives and works remotely from). Leave comp expectation as a suggested number with its
  rationale; the user decides.

`scout apps set <id> --status drafted`.

### 5. Report back

In chat, short:
- verdict + the one-line reason
- arrangement / pay / tier results with the key source
- what was written (full paths), PDF page count
- open questions and any `unset:` preferences
- next step for the user: review, submit by hand, then
  `scout apps set <id> --status applied`

## After the user applies

Status moves to `applied`. From then on `scout run` flags the posting in the
digest's **Disappeared** section if the requisition is pulled; then set
`--status pulled`.

## Improving this skill

When the user corrects a verdict, a preference reading or a resume choice, fix
the cause: update `preferences.yaml` (private) or this file (public, no personal
data) so the next evaluation gets it right.
