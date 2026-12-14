# CLAUDE.md — instructions for the dev agent

## Project

A public dashboard of SEC 13F holdings for a tracked list of hedge fund managers (see `ingest/funds.json`), with signals derived across managers, stocks, sectors, and quarters.

Read the navigation index in `docs/PLAN.md` first. Check milestone status and open acceptance criteria, then read the relevant contracts, milestone and verification sections before editing. Work one milestone at a time, in order. Complete every acceptance criterion before starting the next milestone.

See `docs/ARCHITECTURE.md` for pipeline diagrams and `docs/METHODOLOGY.md` for published definitions.

## Search

Start with source files. For routine searches use
`rg -g '!package-lock.json' -g '!**/fixtures/*.json' -g '!docs/screenshots/**' PATTERN`.
Read lockfiles for dependency resolution. For subset parity start with
`ingest/test_subset_fixture.py` and `web/src/subsetSignals.test.ts`, then inspect the relevant fixture rows.

## Stack

- Ingest: Python 3.12, edgartools, pandas, firebase-admin, google-cloud-storage, security-master (ticker, issuer and sector by FIGI; a PyPI release pinned in `ingest/requirements.txt`).
- Web: Vite, React, TypeScript, react-router-dom, Tailwind v4, shadcn/ui (table, tabs, badge, input, select, button, checkbox — nothing else), Recharts, Firebase JS SDK.
- Data: Firestore (derived documents the site reads), Google Cloud Storage (raw XML + Parquet), Firebase Hosting.
- CI: GitHub Actions — monthly ingest cron (idempotent; catches late filers) and deploy on push to `main`. `ci.yml` runs ruff and pytest on a push that touches `ingest/`.

## Commands

The dev machine is Windows / PowerShell. Python is 3.12 locally and in CI (`py -3.12 -m venv .venv`). Node is 24 locally and in CI.

```powershell
# ingest
cd ingest
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest
ruff format .
ruff check .
python ingest.py --dry-run
python ownership.py --dry-run
python quarterly.py --dry-run

# web
cd web
npm install
npm run dev
npm run test
npm run build

# firebase (repo root, one-time, user runs it)
npx firebase-tools deploy --only firestore:rules
```

## Public repo rules

This repository is PUBLIC.

| Name | Kind | Where |
|---|---|---|
| `FIREBASE_SERVICE_ACCOUNT` | secret | GitHub Actions secret only |
| `EDGAR_IDENTITY` | secret (it is the user's email) | GitHub secret + `ingest/.env` |
| `OPENFIGI_API_KEY` | secret | GitHub secret + `ingest/.env` |
| `ANTHROPIC_API_KEY` | secret, optional (quarterly AI notes) | GitHub secret + `ingest/.env` |
| `GCS_BUCKET`, `FIREBASE_PROJECT_ID` | public variable | GitHub variable + `.env` |
| `VITE_FIREBASE_API_KEY`, `VITE_FIREBASE_PROJECT_ID`, `VITE_FIREBASE_APP_ID` | public variable | GitHub variables + `web/.env` |

- Never commit `.env` or any key file. `.gitignore` covers them; do not weaken it.
- Never print, log, or echo a secret. Not in scripts, not in workflows.
- The service-account key file lives OUTSIDE the repo (for example `~/keys/13f-sa.json`). Point `GOOGLE_APPLICATION_CREDENTIALS` at it.
- The `VITE_FIREBASE_*` values are public identifiers, not secrets. Access is controlled by `firestore.rules`.
- Workflows use `push`, `schedule`, and `workflow_dispatch` only. Never `pull_request_target`. `permissions: contents: read`, except `ingest.yml` which needs `contents: write` for its keepalive commit (see `docs/PLAN.md`, Milestone 6).

## Where logic lives

- 13F signal math: `ingest/derive.py`. 13D/13G event math: `ingest/ownership_derive.py`. Thresholds and score constants for both: `ingest/signals_config.json`.
- Quarterly issue facts: `ingest/quarterly_derive.py`; its sentences: `ingest/quarterly_text.py`; optional AI notes and their checks: `ingest/quarterly_llm.py`.
- Published signals are computed in Python. The browser only formats and renders, except for Milestone 16A's explicit manager/style subsets: `web/src/subsetSignals.ts` aggregates published manager-quarter rows with published thresholds, verified against Python parity fixtures. It never infers trades or changes position status.
- The Firestore document shapes in `docs/PLAN.md` are the contract between Python and TypeScript. If a shape must change, change the plan first, then both sides.

## Conventions

- Files under ~300 lines. Split before they grow past that. Exception: `ingest/derive.py` — "Where logic lives" above requires all signal math in one file so it stays auditable as a single unit; it runs longer (11 focused functions, one per table) instead of being fragmented across a package.
- Python: typed functions. `derive.py` functions are pure (DataFrame in, DataFrame out). No network calls in tests.
- TypeScript: strict mode. No `any`.
- shadcn components are added only with `npx shadcn@latest add <name>`, and only the 7 listed. Never hand-copy component code. The CLI currently resolves `cn` to an npm package of that name rather than `@/lib/utils`; fix that one import after adding and check `package.json` gained nothing.
- No new dependency without adding it to `docs/PLAN.md` first.
- No `console.log`, `print()` debugging, or commented-out code in commits. (`ingest.py` and `ownership.py` print their dry-run summaries on purpose; that is output, not debugging.)
- Match the naming in `docs/PLAN.md` exactly: function names, document ids, field names.
- Mark a deliberate shortcut with a `# ponytail:` comment that names the ceiling and the upgrade path.

## Git

- Commit directly to `main`. No branches needed.
- Conventional messages: `feat:`, `fix:`, `docs:`, `ci:`, `test:`, `chore:`.
- Run the milestone's checks before every commit.
- When a milestone is done: check its boxes and set its `Status:` line in `docs/PLAN.md` to `done <short sha>` in a small follow-up `docs:` commit.

## 13F gotchas

- `putCall` marks an option row: `PUT` or `CALL`. Blank means shares.
- Options are reported under the underlying stock's CUSIP.
- Puts are "Reported Put Exposure". Never label them "short".
- Values are in dollars for filings since 2023. Older filings used thousands. Some filers never switched: if `value / shares` is ~1000x the real share price, that filer is still reporting thousands (Yale did this through 2025-06-30, then corrected). It does not distort weights, which are relative, but it does distort every dollar figure.
- `13F-HR` and `13F-HR/A` are both fetched, and the amendment type decides what happens (Milestone 11). `RESTATEMENT` replaces the filing it corrects; `NEW HOLDINGS` adds only previously-confidential positions and must be **unioned** with the original — letting it replace the original drops the real portfolio. An amendment with no type on its cover page is skipped and printed, never guessed at. `resolve_amendments()` in `fetch.py` owns this; the fetch window counts report *periods*, not filings, so an amended quarter cannot push the oldest quarter out.
- Splits are never inferred. `ingest/corporate_actions.json` carries them as data with a source per entry, and `split_factor()` restates the prior quarter's shares before status is decided. An unexplained clean multiple sets `split_unverified` (flagged in the UI as `UNADJUSTED?`) and adjusts nothing. The flag keys on value as well as shares, because a split leaves a position's value alone while a purchase moves both.
- A **`13F-NT`** (notice) means the manager holds positions but reported none itself — another manager filed them. Its cover page lists that manager under "List of Other Managers Reporting for this Manager" (name + CIK). `fetch_filings` asks only for `13F-HR`, so an NT quarter would otherwise look exactly like a manager that stopped filing — `stale_manager_lines()` tells the two apart and says which in the run summary. Add the named CIK to `aliases13f`; do not swap the roster `cik`, which would orphan every `managers/`, `manager_quarters/` and `ownership_investors/` doc.
- A manager can drop below the $100M threshold and stop filing legitimately. Check the last filing's real dollar value before assuming the pipeline broke.
- Position status (NEW / ADDED / TRIMMED / UNCHANGED / SOLD_OUT) uses **shares**. Weight change uses **portfolio weight**.
- A manager with no filing in the previous quarter gets `status = null`, not `NEW`.
- edgartools column names vary between versions. Print `df.columns` once and map them explicitly.

## 13D/13G gotchas

- Only `SCHEDULE 13D` / `SCHEDULE 13D/A` / `SCHEDULE 13G` / `SCHEDULE 13G/A` — the structured-XML forms, mandatory since 2024-12-18. Never the legacy `SC 13D` / `SC 13G` text filings.
- EDGAR's index lists a filing once per associated CIK (subject company + every filer). Dedupe by accession, and never treat the index row's CIK as the filer.
- The filer CIK, amendment number, and previous accession come from the filing's XML `headerData`, not from anything `edgartools`' `Schedule13D`/`Schedule13G` objects expose.
- `total_percent` / `total_shares` are the **max** across reporting persons, never a sum — nested entities in one filing report the same aggregate.
- Amendments **are** the data here — the opposite of the 13F `13F-HR/A` rule. Every amendment changes the position.
- No prior filing in our log for that `(investor, cusip)` pair ⇒ event `null`, never `NEW` — same idea as `status = null` in the 13F table.
- Both `--dry-run` modes must not advance remote state: no Firestore writes, no `securities/` cache write-back (`ensure_securities(..., persist=False)`), no GCS archive or state write. Reads and local computation are fine.
- `GCS_BUCKET` is required for the ownership pipeline; it has no "skip archive" fallback.
- Each run rewrites `ownership/feed` and only the issuer/investor docs touched by that run's new filings (Firestore's free tier is 20K writes/day) — use `--rebuild` to force every doc.

## Form 4 gotchas

- `Form4.parse_xml(xml)` returns the `Form4` object. `Form4.from_xml(xml)` is broken and raises `TypeError`. Always call `parse_xml`.
- The SEC transaction `code` is authoritative; `to_dataframe()`'s `Transaction Type` column is not (it labels code `A` as `Derivative_Purchase`). Classify on `code`, never on that label.
- `P` = `BUY`, the only real open-market purchase.
- `S` = `SELL`. Classify by `aff10b5_one` using the table below.
- `A` = `AWARD`, a grant. Never a purchase.
- `M`, `X` = `EXERCISE`. Never a purchase.
- `F` = `TAX`, shares withheld to pay withholding tax. Never a sale.
- `G` = `GIFT`. Never a sale.
- The insider universe comes from `meta/holder_counts`. If that document is absent, the pipeline stops with an error — it never falls back to a universe-wide fetch.
- Report planned and discretionary totals separately. Never sum them.
- A joint Form 4 lists several reporting owners (a fund, its GP, the people behind it), and the log holds each transaction once per owner. Count buyers and sellers by `filer_group`; sum and list `is_primary` rows only. Person docs keep every row.

| Sale checkbox | Classification |
|---|---|
| `True` | Planned (Rule 10b5-1) |
| `False` | Discretionary |
| `None` | Not stated, neither category |

## Quarterly issue gotchas

- No new signal math. Every number is a count or sum over rows sections A–K of `docs/PLAN.md` define; change section M first.
- Event sections key on `filed_at`, never the event or transaction date.
- A window that starts before a pipeline's `start_date` goes in `noData` and reads "no data", never 0.
- `holders13f` comes from `stock_quarter_summary` at the issue's period, not `meta/holder_counts`.
- A missing or stale Parquet table means exit 1 and write nothing. Never publish half an issue.
- Never put a 13D `purpose`, a Form 4 footnote or a person's name in the issue or a prompt.
- No puts in the issue. Never the word "short".
- AI text is untrusted model output: checked field by field, dropped (never repaired) on any failure, rendered as plain text.

## Adding a manager

No code changes — it's data-driven end to end.

1. Find their 10-digit CIK on [EDGAR full-text search](https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany).
2. Add one entry to `ingest/funds.json`: `{ "cik": "...", "name": "Exact EDGAR filer name", "short": "ShortName", "cluster": "Some Label" }`.
   `cluster` is freeform — reuse an existing label or start a new one; `clusters()` in `derive.py` just groups by whatever's there.
   Optional `"aliases": ["cik", ...]` lists other CIKs the same firm files 13D/13G under (Elliott and Icahn each use several). To find them, run `python ownership.py --dry-run` and read its "unmatched filers that look like roster names" print.
   Optional `"aliases13f": ["cik", ...]` is the 13F counterpart: other CIKs the same book is filed under. Rows from all of them carry the roster `cik`/`short` and `collapse()` sums them into one book, so **never** list a CIK whose filing duplicates the primary's — only one that reports a separate slice or takes over. The two alias fields are deliberately separate: Elliott's and Icahn's 13D/13G aliases also file 13F-HR, and reusing one field would double-count them.
3. `python ingest.py --dry-run` first — check the new manager's top-10 holdings and PUT/CALL counts print sanely — then a real run.
4. Nothing else to touch: every signal in `derive.py` iterates `funds` from `funds.json`, so consensus, similarity, sector rotation, etc. pick the new manager up automatically on the next ingest.

## Stop and ask the user when

- A CIK's EDGAR name does not match the manager in `ingest/funds.json`.
- edgartools columns differ from what the plan expects.
- Any GCP or Firebase permission error.
- A new dependency seems needed.
- A step needs the Firebase or GCP console.
- A signal definition in the plan is ambiguous.
