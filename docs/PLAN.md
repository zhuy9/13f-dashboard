# Consensus Sheet — Implementation Plan (MVP)

> Implementation contract and milestone history. Complete milestones in order and verify
> every acceptance criterion before advancing.
> [README.md](../README.md) covers use and self-hosting.
> [METHODOLOGY.md](METHODOLOGY.md) defines published numbers and their limitations.

## Navigation

Find outstanding acceptance criteria with `rg -n '^- \[ \]' docs/PLAN.md`.
Check the surrounding milestone's status and prerequisites. Locate headings with
`rg -n '^#{2,4} ' docs/PLAN.md` and read the sections relevant to the task.

| Task | Sections |
|---|---|
| Holdings and signals | Contracts A–I |
| Ownership and insider filings | J (13D/13G), K (Form 4) |
| Copyability | L |
| Quarterly issues | M and Milestone 20 |
| Storage and browser data | Firestore documents |
| Credentials and workflows | Secrets and public-repo safety, Manual setup |
| Validation | Milestone acceptance criteria and Verification (end to end) |

## Context

Build a public web dashboard of SEC Form 13F holdings for a tracked list of well-known conviction managers (see `ingest/funds.json`).
Beyond raw holdings, derive **signals** by aggregating the base dataset `Manager × Security × Quarter` in every direction:
manager → stocks, stock → managers, manager → sectors, quarter → quarter, manager → manager.

13F facts that shape the design:
- Long-only, quarterly, filed up to 45 days after quarter end. No shorts, no cash.
- Options ARE in the filing: each row has `putCall` (PUT / CALL / blank = shares). Options are listed under the **underlying's CUSIP**. Puts are never shown as "short"; they are "Reported Put Exposure".
- Rows carry CUSIP + issuer name only. **No ticker, no sector.** We enrich: CUSIP → ticker (OpenFIGI) → CIK + SIC (SEC) → sector (static map). This cached lookup is the "tiny sec master".
- Values are in **dollars** since 2023 (older: thousands). We load the last 12 quarters, all post-2023 -- 12 is the ceiling: a 16th quarter back would reach 2022-09-30, filed in thousands.
- Citadel and Millennium were **removed** by the user: their 13F is a market-making book and would poison every consensus signal.

Data changes 4×/year. So: **all derived tables are computed once at ingest in Python** and written as read-optimized Firestore docs. Default views only render; custom subsets aggregate locally (Milestone 16A). No backend API, no always-on server, no auth.

## Decisions (locked, confirmed by user)

| Topic | Decision |
|---|---|
| Repo | One **public** GitHub repo, monorepo: `ingest/` + `web/` + `docs/`. Commits go **directly to `main`**. |
| Hosting | **Firebase Hosting** + user's custom domain. Not Vercel. |
| Serving data | **Firestore**: derived, read-optimized docs only — a handful of whole-document reads per page, never a query or an aggregation. Public-read rules. |
| File data | **Google Cloud Storage**: raw 13F XML + Parquet of the base table and every derived table. Blaze plan (billing on, $0 within free tier). Gated by `GCS_BUCKET`. |
| SQL | **No Cloud SQL.** BigQuery external tables over the Parquet later, if wanted. |
| Ingest | Python 3.12 (locally and in CI), `edgartools` + `pandas`, run by **GitHub Actions** (cron + manual). |
| Signals | All 13 signals computed in `ingest/derive.py`. Formulas and thresholds live in `ingest/signals_config.json`. The browser recomputes only explicit custom subsets (Milestone 16A). |
| Managers | Tracked list lives in `ingest/funds.json`, all in the signal set. Cluster labels are manual. See "Adding a manager" in `CLAUDE.md` for the (code-free) process. |
| 13D/13G | Milestone 8: a sibling event pipeline (`ingest/ownership*.py`, daily cron). All `SCHEDULE 13D`/`13D/A` on EDGAR; `SCHEDULE 13G`/`13G/A` only from roster managers (CIK or `aliases`). Structured-XML filings only (from 2024-12-18). Contract in section J. |
| Form 4 | Milestone 17: a third event pipeline (`ingest/insider*.py`, daily cron). Scoped to issuers held by the tracked managers at the latest 13F quarter — universe-wide Form 4 is ~509 filings/day and not fetchable here. Contract in section K. |
| Quarterly | Milestone 20 (**proposed 2026-11-17, not started**): one issue per 13F quarter at `/quarterly` that joins the three pipelines — what managers bought and sold, 13D/13G filings, insider trades. Python computes every number and writes every sentence from templates; an optional LLM pass may add short notes, each checked field by field against the numbers. Contract in section M. |
| History | Last **12 quarters** per manager, then trimmed to the newest 12 periods overall so one stale filer cannot add near-empty quarters. QoQ status on quarters that have a prior quarter in the window. |
| Frontend | Vite + React + TS + **react-router-dom** + **Tailwind v4 + shadcn/ui** (7 components) + Recharts + Firebase JS. Pages: `/patterns`, `/managers`, `/manager/:cik`, `/stock/:symbol`; Milestone 8 adds `/ownership`, `/investor/:cik`; Milestone 17 adds `/insiders`, `/insider/:cik`. No auth. No per-user manager selection in MVP. |
| Agent docs | `CLAUDE.md` = agent instructions. `AGENTS.md` = symlink to it, recorded in git (real on Linux/GitHub; pointer file on Windows without the symlink privilege). `docs/PLAN.md` = this plan. |

## Architecture

```
GitHub Actions (monthly cron + manual; commits data/last_ingest.json so GitHub keeps the schedule enabled)
  └─ ingest/ingest.py
       ├─ fetch.py   : EDGAR ──► last 12 13F-HR per manager (edgartools) ──► normalized rows
       ├─ enrich.py  : CUSIP→FIGI (OpenFIGI), FIGI→ticker/CIK/SIC/sector (security-master); cached in Firestore securities/
       ├─ derive.py  : base table ──► manager_quarter_summary, manager_sector_exposure, stock_quarter_summary,
       │                            stock_trend, consensus tables, sector_rotation, similarity, options_exposure
       └─ store.py   : GCS (raw XML + Parquet) and Firestore (meta/, managers/, manager_quarters/, stocks/, signals/)

GitHub Actions (daily cron; Milestone 8)
  └─ ingest/ownership.py
       ├─ ownership_fetch.py  : EDGAR full-index ──► SCHEDULE 13D/13G (structured XML) ──► one row per filing
       ├─ enrich.py           : same securities/ cache (OpenFIGI FIGI first; issuer CIK ──► ticker hint only without one)
       ├─ ownership_derive.py : filings ──► events (NEW / INCREASED / … per investor × issuer) ──► stakes
       └─ ownership_store.py  : GCS state (parquet/ownership_filings.parquet) + Firestore (ownership/, ownership_issuers/, ownership_investors/)

GitHub Actions (daily cron + manual)            # Milestone 17
  └─ ingest/insider.py
       ├─ insider_fetch.py   : meta/holder_counts ──► issuer CIKs ──► Form 4/4A index ──► one row per transaction
       ├─ insider_derive.py  : transactions ──► trades (BUY / SELL / AWARD / EXERCISE / TAX / …) ──► clusters, summaries, vs_13f
       └─ insider_store.py   : GCS state (parquet/insider_transactions.parquet) + Firestore (insider/, insider_issuers/, insider_people/)

GitHub Actions (last step of the monthly ingest job)   # Milestone 20, proposed
  └─ ingest/quarterly.py
       ├─ quarterly_derive.py : 13F Parquet (C, E, F) + ownership events + insider trades ──► issue facts
       ├─ quarterly_text.py   : facts ──► headline, lede, one sentence per section (fixed templates)
       ├─ quarterly_llm.py    : optional (20.5); facts ──► AI notes, validated field by field
       └─ Firestore quarterly/{period} + quarterly/index (written in place, not under datasets/)

GitHub Actions (on push to main, paths web/**) ──► npm run build ──► Firebase Hosting ──► custom domain

Browser: one Firestore read per page (signals/{period}, manager_quarters/{cik}_{period}, stocks/{symbol}) + meta/latest once.
```

## Repo layout

```
13f/
  README.md  CLAUDE.md  AGENTS.md -> CLAUDE.md  LICENSE  .gitignore
  docs/PLAN.md  docs/ARCHITECTURE.md
  data/last_ingest.json          # written and committed by the ingest workflow
  firebase.json  .firebaserc  firestore.rules
  .github/workflows/ingest.yml  .github/workflows/deploy.yml  .github/workflows/ownership.yml  .github/workflows/insider.yml
  .github/workflows/ci.yml       # ruff + pytest on a push that touches ingest/
  .github/actions/setup-ingest/action.yml   # Python 3.12 + deps + pytest + SA key, shared by the 3 ingest workflows
  ingest/
    requirements.txt  pyproject.toml  funds.json  signals_config.json  .env.example
    ingest.py         # CLI + orchestration only (13F)
    pipeline.py       # shared by the 3 CLIs: config, credentials, run summary, GCS filing log, fetch loop, publish
    fetch.py          # edgartools fetch + normalize + edgar_ticker_hints
    enrich.py         # OpenFIGI (CUSIP→FIGI) + security-master lookups + securities cache
    derive.py         # all 13F derived tables (pure pandas, no I/O)
    store.py          # GCS + Firestore writes (13F)
    ownership.py           # CLI + orchestration (13D/13G, Milestone 8)
    insider.py             # CLI + orchestration (Form 4, Milestone 17)
    insider_fetch.py       # Form 4/4A listing + XML parsing, scoped by meta/holder_counts
    insider_derive.py      # transaction codes -> trades, clusters, summaries (pure)
    insider_store.py       # Firestore insider docs (state I/O lives in pipeline.py)
    ownership_fetch.py     # EDGAR index listing + structured 13D/13G parsing → one row per filing
    ownership_derive.py    # 13D/13G events, stakes, recent (pure pandas, no I/O)
    ownership_store.py     # Firestore ownership docs (state I/O lives in pipeline.py)
    quarterly.py           # CLI + orchestration (quarterly issue, Milestone 20; no SEC request)
    quarterly_derive.py    # issue facts from 13F tables, ownership events, insider trades (pure)
    quarterly_text.py      # template sentences (pure)
    quarterly_llm.py       # optional AI notes + validator (Milestone 20.5)
    test_fetch.py  test_derive.py  test_enrich.py  test_store.py  conftest.py
    test_ownership_fetch.py  test_ownership_derive.py  test_ownership_store.py
    fixtures/holdings_small.csv  fixtures/ownership_small.csv  fixtures/ownership_13d.xml  fixtures/ownership_13g.xml
  web/
    package.json  vite.config.ts  tsconfig.json  tsconfig.app.json  index.html  components.json  .env.example
    src/
      main.tsx  App.tsx  index.css  firebase.ts  types.ts  format.ts  format.test.ts
      ownershipTypes.ts  ownership.ts  ownership.test.ts   # 13D/13G doc types + pure filter/label helpers
      quarterlyTypes.ts  quarterly.ts  quarterly.test.ts   # Milestone 20: issue doc types + pure helpers
      data.ts                       # Firestore reads (one function per doc type)
      lib/utils.ts                  # shadcn cn()
      hooks/                        # useAsyncData, useSortableRows, useActiveSection
      context/MetaContext.tsx       # meta/latest fetched once, shared across pages
      components/ui/*               # shadcn-generated only: table, tabs, badge, input, select, button, checkbox
      components/*                  # Header, Footer, SymbolSearch, StatusBadge, SideBadge, SectorBars,
                                     # Heatmap, StatTile, StockLink, ManagerLink, SortableTableHead, ...
      components/manager/*  components/stock/*  components/ownership/*   # page-specific sub-components
      pages/PatternsPage.tsx  ManagersPage.tsx  ManagerPage.tsx  StockPage.tsx  OwnershipPage.tsx  InvestorPage.tsx
      pages/patterns/*.tsx          # one small component per signal table
    public/                         # favicon.svg, icons.svg (sprite; only github-icon is used)
```

## Base dataset and derived tables (the contract for `derive.py`)

### Base table `holdings` (one row per manager × quarter × symbol × side)
```
cik, short, period (YYYY-MM-DD quarter end), filed_at, cusip, symbol, ticker|null, name, sector, cls,
value (int $), shares (int), put_call ("PUT"|"CALL"|null)
```
- `symbol` = `ticker` when known, else an opaque `_SEC` symbol. Used as the stock key and as the Firestore doc id.
- Duplicate (cik, period, cusip, put_call) rows are summed (13F splits positions across sub-managers).
- `total_value(cik, period)` = sum of `value` over all rows of that filing (equity + options), matching the 13F cover total.
- `periods` = sorted distinct periods in the window. `prev_period(p)` = the previous element; a manager with no filing at `prev_period` gets `prev_weight = null` and `status = null` for that quarter.
- Equity signals use `put_call is null` rows only. Options rows feed only `options_exposure`.

An unresolved security uses `_SEC` followed by 24 uppercase hex characters of
HMAC-SHA256 over its CUSIP. Both pipelines share a random 32-byte key in
admin-only `private/symbol_key`. Keep it stable across refreshes and restores.
Dry runs use an ephemeral key if missing. Missing CUSIPs retain the existing
issuer fallback. The ownership log migrates legacy symbols before publication.
New 13F snapshots use `v2-` plus a UUID hex string to distinguish legacy data.

### A. `manager_quarter_summary` — per (cik, period, symbol), equity only
```
sector, kind
value, shares, weight = value / equity_value   (null when the manager reported no eligible equity)
prev_value, prev_shares, prev_weight
accession                                the filing that reported it; null on a SOLD_OUT row
adj_prev_shares = round(prev_shares * split_factor)   (prior shares on the current share basis)
share_change = shares / adj_prev_shares - 1           (null when there is no prior side)
split_unverified (bool)                  a clean share multiple no corporate action explains
disclosed_by_amendment (bool)            first reported in a 13F-HR/A, not a trade date
change = weight - prev_weight            (percentage points; null when prev unknown)
status: NEW        prev absent, current present
        ADDED      shares > prev_shares
        TRIMMED    shares < prev_shares
        UNCHANGED  shares == prev_shares
        SOLD_OUT   prev present, current absent  (emit a row: value 0, weight 0, change = -prev_weight)
        null       no prior quarter for this manager in the window
```
`kind` is EQUITY / NOTE / WARRANT, from `security_kind()` over the filing's own free-text `Class` field. No UNIT: "unit" in a 13F is nearly always LP or trust units (Icahn `DEPOSITARY UNIT`, SPY `TR UNIT`, KKR `COM UNITS`), which are equity. A 13F carries convertible notes, warrants and units beside common stock and they are not equivalent -- a warrant's reported value is not equity exposure. Sector stays the *issuer's* (a Coinbase convertible reads Technology), so exposure stays economic and `kind` says what the instrument is.

Status uses **shares** (price moves change weight without a trade), compared on a consistent basis: `adj_prev_shares`, not `prev_shares`. `split_factor()` multiplies the ratios of every `ingest/corporate_actions.json` entry effective in `(prev_period, period]`, where `ratio` is new shares per old share (2 for a 2-for-1 forward, 0.1 for a 1-for-10 reverse — one signed field, since the direction is which side of 1 it sits on). Splits are data, never inferred: an unexplained clean multiple sets `split_unverified` and adjusts nothing.

`equity_value` (Milestone 10) is the sum of a manager-quarter's `eligible_equity` rows: `put_call` blank **and** `kind == EQUITY`. Options are out because an option row's reported value is the underlying's value, not premium or invested capital; notes and warrants are out because they are not the share. ETFs/funds are in. `totals()` publishes both `total_value` (every row, for reconciling against the filing) and `equity_value` (the denominator). NOTE/WARRANT rows stay in this table so the UI can badge them, but every conviction signal downstream consumes `mqs[kind == "EQUITY"]` only, so eligible-equity weights sum to 1.

### B. `manager_sector_exposure` — per (cik, period, sector)
`weight = sum(eligible-equity value in sector) / equity_value`, `prev_weight`, `change`. Same denominator as A, so a manager's sector weights also sum to 1.

### C. `stock_quarter_summary` — per (period, symbol), equity only
```
manager_count, managers_total (managers with a filing this period), pct_holding = manager_count / managers_total
avg_weight, median_weight, max_weight (over current holders), total_value
new_count, added_count, trimmed_count, unchanged_count, sold_out_count
holders:  [{cik, short, value, shares, weight, prev_weight, change, status}]  sorted by weight desc
sold_out: [{cik, short, prev_weight}]
```

### D. `stock_trend` — per symbol, one row per period
`manager_count, avg_weight, median_weight, max_weight, new_managers, exited_managers, net_change, implied_price` (Milestone 18: median of `value / shares` over current holders — the quarter-end price the filers imply, the only price 13F carries; null with no holder. Filers still reporting in thousands push it ~1000x, which the median absorbs unless they are the majority).

### E. Consensus tables — per period, from C (thresholds from `signals_config.json`)
| Table | Filter | Columns | Sort |
|---|---|---|---|
| `consensus_buys` | `new_count + added_count >= consensus_min_managers` | symbol, name, new_buyers, added, avg_weight, avg_weight_increase (mean `change` over NEW+ADDED), score | score desc |
| `consensus_exits` | `sold_out_count + trimmed_count >= consensus_min_managers` | symbol, name, sold_out, trimmed, avg_reduction (mean `change` over SOLD_OUT+TRIMMED) | sold_out desc, trimmed desc |
| `high_conviction` | holders with `weight >= high_conviction_min_weight` count `>= high_conviction_min_managers` | symbol, name, managers (that count), avg_weight, max_weight, new, added | managers desc, avg_weight desc |
| `biggest_new` | status NEW | cik, short, symbol, name, weight, value | weight desc, top 25 |
| `biggest_adds` | status ADDED | cik, short, symbol, name, weight, change, value | change desc, top 25 |
| `biggest_trims` | status TRIMMED or SOLD_OUT | cik, short, symbol, name, weight, change, value | change asc, top 25 |
| `fastest_growing` | from D, latest period, `net_change > 0` | symbol, name, prev_count, count, new_managers, exited_managers, net_change | net_change desc, top 25 |
| `top_signals` | all symbols with `manager_count >= consensus_min_managers` | symbol, name, score, manager_count, avg_weight, new_count, added_count | score desc, top 25 |

**Conviction score** (per period, symbol; constants from config, defaults shown):
```
raw = manager_count
    × (1 + avg_weight / weight_scale)                       # weight_scale = 0.05
    × (1 + new_count × new_bonus)                           # new_bonus = 0.5
    × (1 + added_count × added_bonus)                       # added_bonus = 0.25
    × min(1 + max(avg_change, 0) / accumulation_scale, accumulation_cap)   # 0.02, cap 3
score = round(100 × raw / max(raw over symbols this period))
```
`avg_change` = mean `change` over current holders (NEW counts as +weight). Sanity: 12 managers at 2.5% with no activity → raw 18; 4 managers at 9% with 3 new → raw ≈ 84. The concentrated, recent name ranks higher, as intended. `# ponytail: relative 0–100 within a quarter; not comparable across quarters.`

### F. `sector_rotation` — per (period, sector), from B
`avg_weight, avg_prev_weight, avg_change, increasing (managers with change > sector_move_threshold), decreasing (change < -threshold)`. Sort by avg_change desc.

### G. `manager_similarity` — per period
Vector per manager = equity weights by symbol. **Cosine similarity** matrix over managers with a filing that period. Also `most_similar[cik]` = top 5 others. `# ponytail: cosine only; Jaccard / sector similarity later.`

### H. `options_exposure` — per (period, symbol) with any option row
`equity_holders [cik], call_holders [cik], put_holders [cik]`.

### I. Clusters — per period, from `funds.json` labels
Per cluster: members, `common_holdings` (symbols held by ≥ half the members, top 10 by avg weight), `top_sector` (highest avg sector weight).

`ingest/signals_config.json`:
```json
{ "quarters": 12,
  "consensus_min_managers": 3,
  "high_conviction_min_weight": 0.03,
  "high_conviction_min_managers": 3,
  "sector_move_threshold": 0.005,
  "top_n": 25,
  "score": { "weight_scale": 0.05, "new_bonus": 0.5, "added_bonus": 0.25,
             "accumulation_scale": 0.02, "accumulation_cap": 3 },
  "ownership": { "start_date": "2024-12-18", "exit_below_pct": 5.0, "min_change_pp": 0.1,
                 "recent_events": 300, "purpose_max_chars": 400, "max_events_per_doc": 500,
                 "refetch_overlap_days": 3 } }
```

### J. Ownership (13D/13G) — the contract for `ownership_derive.py` (Milestone 8)

Schedule 13D/13G filings are event-driven, not quarterly: anyone crossing 5% of a company files within 5 business days (13D = intends to influence; 13G = passive) and amends on every material change. They are a second base table beside `holdings`, keyed by filing, not by quarter.

**Base table `ownership_filings`** — one row per accession; persisted as GCS `parquet/ownership_filings.parquet` (the pipeline state and the source of truth for every recompute).
```
accession (str "0001234567-26-001234"), form ("13D"|"13G"), is_amendment (bool), amendment_no (int|null),
filed_at (YYYY-MM-DD), event_date (YYYY-MM-DD|null),
filer_cik (10-digit str, from the XML header), reporting_ciks (list[str]; reporting persons that have a CIK),
investor_name (str), issuer_cik (10-digit str), issuer_name (str), cusip (str), ticker (str|null), symbol (str), sector (str),
shares (int|null), pct (float|null; percent of class, e.g. 7.4), purpose (str|null; 13D Item 4, truncated to purpose_max_chars),
prev_accession (str|null; from the XML header, display only), url (str)
```
- `symbol` = `ticker` when known, else an opaque `_SEC` symbol (same rule as `holdings`).
- `pct` / `shares` = edgartools `total_percent` / `total_shares` (max over reporting persons — nested entities each report the same aggregate, so a sum would double-count). `0.0` with zero reporting persons → `null`.
- A filing whose XML is not structured (`has_structured_data == False`, i.e. `xml()` returned nothing) is **not persisted**; it is retried while inside the `refetch_overlap_days` window. `# ponytail: after that it is lost; a --since rerun recovers it.`

**Derived `ownership_events`** — one row per filing row; pure function. Timeline key `(investor_cik, cusip)`, ordered by `(filed_at, amendment_no or 0, accession)`.
- `investor_cik` = the roster CIK when `filer_cik` or any of `reporting_ciks` is a roster CIK or alias (`funds.json` `aliases`), else `filer_cik`. For roster rows `investor_name`/`short`/`cluster` come from `funds.json`.
- Added columns: `event, prev_pct, change_pp, prev_accession_in_log, is_roster, is_activist, priority, short, cluster`.
- **Event rules, first match wins** (`prev` = the previous row on the same timeline, if any):
  1. no prev and not an amendment → `NEW`
  2. no prev and an amendment → `null` (the prior filing predates our log — unknown; same idea as `status = null` in A)
  3. `prev.pct` is null or `pct` is null → `null` (never infer an exit from missing data)
  4. `prev.pct < exit_below_pct` → `NEW` (re-entry after an exit)
  5. `pct < exit_below_pct` → `EXITED`
  6. `prev.form != form` → `SWITCHED_TO_13D` / `SWITCHED_TO_13G`
  7. `abs(pct − prev.pct) >= min_change_pp` → `INCREASED` / `DECREASED`
  8. otherwise → `UPDATED` (stake unchanged; the amendment changed Item 4 or an agreement — still shown)
- `change_pp = pct − prev.pct` (null if either is null). `is_activist = is_roster and "Activist" in cluster`.
- **Priority** (exactly this table): `HIGH` if (`form == "13D"` and event in {`NEW`, `SWITCHED_TO_13D`}) or (`is_activist` and event in {`NEW`, `INCREASED`, `SWITCHED_TO_13D`}); else `MEDIUM` if (`form == "13D"` and event in {`INCREASED`, `DECREASED`, `EXITED`}) or (`form == "13G"` and event == `NEW`) or (`form == "13D"` and event == `UPDATED` and `is_roster`); else `LOW`.
- Product signal names map onto these (the browser composes labels, Python stores the parts): NEW_MAJOR_HOLDER = `NEW`; NEW_13D = `NEW` and 13D; OWNERSHIP_INCREASE / DECREASE = `INCREASED` / `DECREASED`; MAJOR_HOLDER_EXIT = `EXITED`; KNOWN_ACTIVIST_ENTRY = `is_activist` and (`NEW` or `SWITCHED_TO_13D`).

**Derived `ownership_stakes`** — the latest event row per `(investor_cik, cusip)`; `is_current = pct is not null and pct >= exit_below_pct`.

**Derived `recent`** — the newest `recent_events` event rows by `(filed_at desc, accession desc)`.

Config keys (`signals_config.json` → `ownership`): `start_date` (first filing date ingested), `exit_below_pct`, `min_change_pp`, `recent_events`, `purpose_max_chars`, `max_events_per_doc`, `refetch_overlap_days`.

### K. Insider transactions (Form 4) — the contract for `insider_derive.py` (Milestone 17)

**Why this is scoped and 13D/13G is not.** Form 4 volume is a different order of magnitude:
**3,052 unique accessions over 6 trading days** (~509/day) against 30-50/day for the whole 13D/13G
family. Universe-wide Form 4 is not fetchable on this budget. The insider universe is therefore
**issuers held by at least `universe_min_holders` tracked managers at the latest 13F quarter**,
read from `meta/holder_counts` — the same document `ownership.py` already reads, so the three
pipelines share one join key and one notion of "a stock we cover". `predecessor_ciks` adds the
CIKs an issuer filed under before a reorganization gave it a new one, under the same symbol
(Milestone 19.1).

Consequences to honour, not work around:
- The universe **moves** each 13F quarter. A stock every manager sold leaves it. Trades already on
  file for that symbol are **kept and still served**; only new fetching stops. Never delete history
  because the universe shrank.
- If `meta/holder_counts` is absent (ingest has never run), the pipeline **stops with an error**
  rather than falling back to universe-wide. `None` is not an empty universe — same rule as
  `read_holder_counts` returning `None` rather than `{}`.

**Base table `insider_transactions`** — one row per **transaction line**, not per filing: a Form 4
routinely reports several. `TRANSACTION_COLUMNS`, in order:

```
accession form is_amendment filed_at transaction_date issuer_cik issuer_name symbol
owner_cik owner_name is_director is_officer is_ten_pct_owner officer_title
is_derivative security code shares price value acquired_disposed shares_after
aff10b5_one footnotes url
```

`symbol` resolution, in order: the SEC's own `{cik10: ticker}` map (invert
`enrich.sec_ticker_to_cik(identity)` — the same map that already hints OpenFIGI for the other two
pipelines, so the three converge on one symbol space), then the ticker in the Form 4 XML, then
`"_ISSUER" + issuer_cik`. An XML ticker that is a placeholder (`NONE`, `N/A`, `NA`, blank — what
unlisted funds file) counts as no ticker, or every such issuer merges into one fake stock. **Form 4 carries no CUSIP**, so `ensure_securities`/OpenFIGI is not used
here at all; `sector` comes from the existing `stocks/{symbol}` doc when one exists, else `Unknown`.

**Derived `insider_trades`** — pure function; adds `kind, role, is_open_market, is_planned,
is_discretionary_sale, first_buy_in_window, holders13f, priority`. Timeline key
`(owner_cik, issuer_cik)`, ordered by `(transaction_date, filed_at, accession)`.

**Transaction code → `kind`. Exhaustive, and the whole point of the product.** The SEC code is
authoritative; edgartools' own `Transaction Type` label is not (it reports code `A` as
`Derivative_Purchase`). **Key on `code`, never on that label.**

| code | `kind` | Must never be presented as |
|---|---|---|
| `P` | `BUY` | — this is the only real open-market purchase |
| `S` | `SELL` | a discretionary sale when the checkbox is true or unstated |
| `A` | `AWARD` | a purchase — it is a grant, the insider paid nothing |
| `M`, `X` | `EXERCISE` | a purchase |
| `F` | `TAX` | a sale — these are shares withheld to pay withholding tax |
| `G` | `GIFT` | a sale |
| `C` | `CONVERSION` | a purchase |
| `D` | `DISPOSITION_TO_ISSUER` | an open-market sale |
| anything else (`J K L U V W Z I E H O`) | `OTHER` | anything |

- `is_open_market = code in {"P", "S"}`. `is_planned = aff10b5_one is True`.
- `is_discretionary_sale = code == "S" and aff10b5_one is False`. An absent checkbox
  (`None`) means "not stated" and belongs to neither sale category.
- `role` from the three booleans: `"Officer"` (append `officer_title` when present), `"Director"`,
  `"10% Owner"`, joined by `", "` in that order; `"Other"` when none is set.
- `first_buy_in_window`: `True` when `kind == BUY` and this owner has no earlier `BUY` on this
  timeline within `first_buy_lookback_days`; **`null`** when our log does not reach that far back
  from `start_date` — absence of evidence is not evidence, the same rule as `status = null` in A and
  `event = null` in J.
- `holders13f`: tracked managers holding this symbol at the last 13F quarter, from
  `meta/holder_counts`. Identical field, meaning and null-semantics as the J event row.
- `filer_group`, `is_primary` (Milestone 20.0): a joint Form 4 lists several reporting owners (a
  fund, its general partner, its adviser, the people behind them), and the base table holds each
  transaction line once **per owner**. `filer_group` = the smallest `owner_cik` among owners linked
  by filing together (owners on one accession are linked; links chain across accessions).
  `is_primary` = the row's owner is the smallest `owner_cik` on its accession, so exactly one copy
  of each transaction line is primary.
- Every count of buyers or sellers counts distinct `filer_group`, never `owner_cik`. Every share or
  value sum, every trade list on an issuer doc or the feed, and every trade count uses `is_primary`
  rows only. Person docs (`insider_people/{cik}`) keep all of that owner's rows.

**Priority** (exactly this table, first match wins):
`HIGH` if `kind == BUY` and `is_open_market` and (`value >= min_open_market_value` or
`first_buy_in_window is True`); else `MEDIUM` if `kind == BUY`, or (`is_discretionary_sale` and
`value >= min_open_market_value`); else `LOW`.

**Derived `insider_clusters`** — per symbol, distinct `filer_group` with a `BUY` whose
`transaction_date` falls in the last `cluster_window_days`, counted back from the newest `filed_at`
on file (not the newest `transaction_date`: one filer's mistyped future date would move the window
past every real trade); kept when the count is `>= cluster_min_insiders`. Cluster buying is the one insider signal with real published support;
single buys are noise more often than not, which is why it gets its own table.

**Derived `insider_issuer_summary`** — per symbol: `buyers, sellers, boughtShares, soldShares,
boughtValue, soldValue, discretionarySellers, plannedSellers, lastTradeAt`, each computed over
open-market rows only. Planned and discretionary sales are counted separately and **never summed
into one "insider selling" number**.

**Derived `insider_vs_13f`** — the cross-pipeline table, and the reason this lives in the same
product: symbols with at least one open-market `BUY` in `cluster_window_days` **and**
`holders13f >= 1`, sorted by `(holders13f desc, buyers desc, boughtValue desc)`. "Insiders are
buying something the tracked managers already own" is a statement neither pipeline can make alone.

**Derived `recent`** — the newest `recent_trades` rows by `(filed_at desc, accession desc)`.

Config keys (`signals_config.json` → `insider`): `start_date`, `universe_min_holders`,
`min_open_market_value`, `cluster_min_insiders`, `cluster_window_days`, `first_buy_lookback_days`,
`recent_trades`, `max_trades_per_doc`, `refetch_overlap_days`, `footnote_max_chars`,
`predecessor_ciks` (current issuer CIK -> the CIKs it used to file under).

### L. Copyability — per manager, from A (Milestone 18)

How well a 13F clone can mechanically track a manager. Copying a filing that is 45-135 days old
works when the manager trades rarely and holds a few names in size. No returns are involved: this
ranks how much of a book survives the lag, not whether the book is any good. Equity rows only.
```
cik, short, quarters (periods with a filing in the window)
turnover      mean over quarters with a prior filing of 0.5 x sum |change|  (NEW = +weight, SOLD_OUT = -prev_weight); null with no such quarter
top10_weight  sum of the ten largest weights at the manager's latest quarter
new_held_after4   share of NEW positions still held (value > 0) four quarters later, over NEW positions whose +4 quarter is in the window and was filed; null when none qualify
```
Published as `meta/latest.copyability[]`.

### M. Quarterly issue — the contract for `quarterly_derive.py` (Milestone 20, proposed)

One document per 13F quarter. It says in short tables and plain sentences what changed: what the
tracked managers bought and sold, where they disagree, which large holders filed a 13D/13G, and
what insiders did. It joins the three pipelines and adds no signal math of its own: every number
is a count or a sum over rows that sections A–K already define.

**Issue period `P`.** The newest period in `meta/latest.periods` that (1) has
`len(filed) / len(managers) >= min_coverage`, from `meta/latest.coverage`, and (2) is not the
oldest period in the list. A quarter that only a few early filers have reported is never an issue.
`prev` = the period just before `P` in that list.

**Windows** — pure `windows(period, prev_period, today) -> dict`, all dates `YYYY-MM-DD`, both
ends inclusive:
```
quarter = { start: prev_period + 1 day, end: period }                               # the quarter the 13F reports
since   = { start: period + 1 day,      end: min(today, next quarter end after period) }   # what was filed after it
```
- 13F sections describe `quarter` only.
- Event sections (13D/13G, Form 4) report both windows and key on **`filed_at`**, never the event
  or transaction date: `event_date` can be null, and one mistyped transaction date sits years away
  (see `insider_derive._window`). The page says "filed between".
- A window that starts before a pipeline's `start_date` (`ownership.start_date`,
  `insider.start_date`) is listed in that section's `noData`. The log does not cover it, and "no
  data" is not "nothing happened" — the same rule as `status = null` in A.

**Inputs** (read-only):
- GCS `parquet/<table>/<P>.parquet` for `stock_quarter_summary` (C), `biggest_new` and
  `high_conviction` (E), `sector_rotation` (F); plus `parquet/high_conviction/<prev>.parquet`.
- GCS `parquet/ownership_filings.parquet` → `ownership_derive.events(log, funds, cfg["ownership"], holders)`.
- GCS `parquet/insider_transactions.parquet` → `insider_derive.trades(log, cfg["insider"], holders)`.
- `holders` = `{symbol: manager_count}` from C at `P`, rows with `manager_count > 0`. **Not**
  `meta/holder_counts`: that doc is the latest quarter only, and a back issue must count holders
  at its own quarter.
- `meta/latest`: `periods`, `managers`, `coverage`, `datasetId`, `updatedAt`.

**Stale-table guard.** Each per-period Parquet above must exist, and its GCS `updated` time must
be no older than `meta/latest.updatedAt − 6 hours` (the archive is written minutes before the
snapshot is published, in the same ingest run). If not: exit 1, write nothing. `write_gcs` is
best-effort per object, so an old table can sit beside a new snapshot, and an issue built from it
would be wrong without looking wrong.

**Sections.** Fixed ids, fixed order — the array order is the page order. Rows whose symbol
starts with `_` (no ticker) are dropped everywhere. `total` = rows that passed the filter;
`rows` = the first `rows_per_section` after sorting (for an event section: per window), unless
"no cap". Event sections (`stakes`, `insider_buys`, `insider_sales`) also carry
`windowTotals{quarter, since}`: rows that passed, per covered window, before the cap. `min` = `consensus_min_managers`. From C: `buyers = new_count + added_count`,
`sellers = trimmed_count + sold_out_count`, `net = buyers − sellers`. A **split** row is one with
`buyers >= min and sellers >= min and abs(net) < min` — a near-tie. The three 13F lists are
disjoint: a split row is never in `bought` or `sold`.

| id | Source and filter | Sort | Row fields (camelCase in Firestore) |
|---|---|---|---|
| `bought` | C at `P`; `buyers >= min and net > 0`, not a split row | net desc, buyers desc, symbol | symbol, name, buyers, sellers, net, newCount, addedCount, trimmedCount, soldOutCount, managerCount, avgWeight, buyerManagers[{cik, short}] (holders with status NEW or ADDED, weight desc), contested (`sellers >= min`) |
| `sold` | C at `P`; `sellers >= min and net < 0`, not a split row | net asc, sellers desc, symbol | as `bought`, with sellerManagers[{cik, short}] (holders with status TRIMMED, then `sold_out[]`) in place of buyerManagers; contested = `buyers >= min` |
| `split` | C at `P`; split rows | buyers + sellers desc, symbol | symbol, name, buyers, sellers, net, buyerManagers[], sellerManagers[] |
| `new_positions` | E `biggest_new` at `P`, as is | (already weight desc) | cik, short, symbol, name, weight, value |
| `conviction` | E `high_conviction` at `P` and `prev`; no cap | ENTERED, STAYED, LEFT; then managers desc, avgWeight desc | symbol, name, managers, avgWeight, maxWeight, change: `ENTERED` (on `P`'s list only), `STAYED` (both), `LEFT` (on `prev`'s only; values from `prev`) |
| `sectors` | F at `P`, as is; no cap | (already avg_change desc) | sector, avgWeight, avgPrevWeight, avgChange, increasing, decreasing |
| `stakes` | J events with `filed_at` in a covered window and `event` not null; keep (`is_roster` and event != `UPDATED`) or (`priority == "HIGH"` and `holders13f >= 1`) | is_roster desc, filed_at desc, accession desc | window, filedAt, form, event, priority, investorCik, investorName, short, isRoster, isActivist, symbol, issuerName, pct, changePp, holders13f, url. **Never `purpose`** — it is free text from the filer |
| `insider_buys` | K `is_primary` trades with `kind == "BUY"` and `filed_at` in a covered window, grouped by symbol | buyers desc, value desc, symbol | window, symbol, issuerName, buyers (distinct `filer_group`), value (sum), holders13f, isCluster (`buyers >= insider.cluster_min_insiders`) |
| `insider_sales` | K `is_primary` trades with `code == "S"`, same windows, grouped by symbol; sellers are distinct `filer_group`; keep `discretionarySellers >= 1` | discretionarySellers desc, discretionaryValue desc, symbol | window, symbol, issuerName, discretionarySellers, discretionaryValue (over `is_discretionary_sale` rows), plannedSellers, plannedValue (over `is_planned` rows), holders13f |
| `cross` | symbols in at least two of the three sets below | number of signals desc, net desc (nulls last), symbol | symbol, name, signals[] (subset of `"13F"`, `"13D"`, `"INSIDER"`, in that order), buyers, net (both null without `13F`), investor, investorCik, isRoster (the `short` else `investorName`, the CIK and the roster flag of the newest matching event; all null without `13D`), insiderBuyers (0 without `INSIDER`) |

`cross` sets: `13F` = every `bought` row **before** the cap. `13D` = a J event with
`priority == "HIGH"` and event in {`NEW`, `INCREASED`, `SWITCHED_TO_13D`} in either covered
window. `INSIDER` = at least `cross_min_insider_buyers` distinct BUY filer groups over the
covered windows together. `name` comes from C at `P` when the symbol is there, else the issuer name on
the event or trade.

Rules that carry over and must not be re-decided here: planned and discretionary sales use
`is_planned` / `is_discretionary_sale` exactly as section K defines them and are never summed;
event rows with `event = null` are unknown, not new; puts are not in this issue at all (options
are left out of v1).

**`totals`** = sums over C at `P`: `opened` = `new_count`, `closed` = `sold_out_count`, `added`,
`trimmed`, `unchanged`. **`coverage`** = `{filed: len(filed), total: len(managers), missing: [short]}`
for `P`.

**Text** — `quarterly_text.py`, pure. `headline`, `lede`, and one `summary` sentence per section
come from fixed templates over the facts (Milestone 20.3 lists them). The browser never writes a
sentence. Template text is always present.

**AI notes** — optional (Milestone 20.5). `ai` is `null`, or
`{model, generatedAt, factsHash, headline|null, lede|null, notes{sectionId: text}}`. Each field is
model output that passed the validator on its own; a field that fails is dropped, never repaired.
When `ai` or a field is missing the page shows the template text.

Config keys (`signals_config.json` → `quarterly`): `rows_per_section` (10), `min_coverage` (0.8),
`cross_min_insider_buyers` (2), `ai_model` (`"claude-fable-5-1"`), `ai_max_tokens` (1500).

Known limit (mark it with a `# ponytail:` comment in `quarterly.py`): a back issue counts
`holders13f` at its own quarter, but reads the ownership and insider logs as they are on file
today. An issue is a view that can be rebuilt, not an archive of what was known then.

## Firestore documents (what the browser reads)

13F paths below (except `meta/latest` and `securities/`) are relative to
`datasets/{meta/latest.datasetId}/`. Every snapshot has an ID; readers no longer fall back to the
unprefixed pre-snapshot paths (removed 2026-09-25, see "Legacy stock latest").

| Doc | Content | Read by |
|---|---|---|
| `meta/latest` | `datasetId, latestPeriod, periods[], managers[{cik, short, name, cluster}], clusters[{label, members, commonHoldings, topSector}], coverage[{period, filed[], missing[]}], copyability[L rows], methodologyVersion, securityMaster{commit, sectorScheme, built, legacyEntries}, updatedAt` | every page, once |
| `meta/symbols` | `symbols[{symbol, name, sector}]` | the search box, on first focus only |
| `managers/{cik}` | `cik, name, short, cluster, periods[]` | manager page |
| `manager_quarters/{cik}_{period}` | `filedAt, totalValue, equityValue, filings[{accession, url, filedAt, isAmendment, amendmentType, filerCik}], count, counts{new,added,trimmed,unchanged,soldOut}, positions[A rows incl. SOLD_OUT], sectors[B rows], mostSimilar[{cik, short, score}], options{calls[symbol], puts[symbol]} (Milestone 18: symbols this manager reported an option side on, from H)` | manager page |
| `stocks/{symbol}` | `symbol, name, sector, kind, trend[D rows]` — identity and trend only; every quarter's holder table, newest included, lives in `stock_quarters/` | stock page |
| `stock_quarters/{symbol}_{period}` | C summary + holders (including accession), soldOut, options, filings[SourceFiling] | selected stock quarter; absent means unavailable |
| `signals/{period}` | all E tables, F, G (`ciks[]`, `matrix[][]`), H (symbols with options only) | patterns page |
| `securities/{cusip}` | enrichment cache with `securityMaster{commit, sectorScheme, built}` for new resolutions (ingest only; not publicly readable) | — |
| `meta/holder_counts` | `period, counts[{symbol, n}]` — how many tracked managers held each symbol at `period` | the ownership pipeline, once per run (not the browser) |
| `ownership/feed` | `updatedAt, startDate, lastFiledAt, counts{filings, investors, issuers}, headline{asOf, windowDays, windowSince, filingsInWindow, startDate, new13dSinceStart, activistEntriesSinceStart}, events[J event rows, newest first, ≤ recent_events]` | ownership page |
| `ownership_issuers/{symbol}` | `symbol, issuerCik, issuerName, sector, holders[J stake rows with is_current], events[newest first, ≤ max_events_per_doc]` | stock page (second read; absent ⇒ section hidden) |
| `ownership_investors/{cik}` | `cik, name, short\|null, cluster\|null, isRoster, isActivist, stakes[current], events[newest first, ≤ max_events_per_doc]` | investor page; manager page (second read) |
| `insider/feed` | `updatedAt, startDate, lastFiledAt, universe{symbols, asOfPeriod}, counts{filings, trades, issuers, people}, headline{asOf, windowDays, windowSince, openMarketBuys, discretionarySales, clusterBuys}, trades[K rows, newest first, ≤ recent_trades], clusters[], vsThirteenF[]` | insiders page |
| `insider/clusters` | `symbols[]` — the symbols in `insider/feed.clusters`, rewritten with it every run | stock page cluster badge (so a stock page does not download the whole feed) |
| `insider_issuers/{symbol}` | `symbol, issuerCik, issuerName, sector, summary{K issuer_summary}, people[{ownerCik, ownerName, role, buys, sells, netShares, lastTradeAt}], trades[newest first, ≤ max_trades_per_doc]` | stock page (third read; absent ⇒ section hidden) |
| `insider_people/{cik}` | `cik, name, roles[], issuers[{symbol, issuerName, role, netShares}], trades[newest first, ≤ max_trades_per_doc]` | insider person page |
| `quarterly/index` (Milestone 20) | `updatedAt, issues[{period, label, headline, builtAt}]` newest first | quarterly page (first read; issue picker) |
| `quarterly/{period}` (Milestone 20) | `period, prevPeriod, label, builtAt, datasetId, windows{quarter{start, end}, since{start, end}}, coverage{filed, total, missing[short]}, totals{opened, closed, added, trimmed, unchanged}, headline, lede, sections[{id, title, summary, total, windowTotals?, noData[], rows[M rows]}], ai` (`null`, or `{model, generatedAt, factsHash, headline\|null, lede\|null, notes{sectionId: text}}`) | quarterly page (second read) |

J event row (camelCase): `accession, form, isAmendment, amendmentNo, filedAt, eventDate, investorCik, investorName, short, isRoster, isActivist, issuerCik, issuerName, symbol, sector, shares, pct, prevPct, changePp, event, priority, purpose, url, holders13f`. `holders13f` is the one field that joins the two pipelines: `ingest.py` writes `meta/holder_counts` from C at its latest period, `ownership.py` reads that doc once per run and passes the map into `ownership_derive.events`, which stays pure. It is a count as of the last 13F quarter, always older than the filing it sits beside; `null` means the map was missing (the ownership pipeline ran before ingest ever did), which is not the same as `0`. J stake row: `investorCik, investorName, short, isRoster, isActivist, issuerCik, issuerName, symbol, sector, form, pct, shares, changePp, event, filedAt, accession, url`. `ownership_issuers` ids use `quote(symbol, safe='')` / `encodeURIComponent`, like `stocks/`. Each run rewrites `ownership/feed` and **only** the issuer/investor docs touched by that run's new filings (Firestore free tier: 20K writes/day); `--rebuild` rewrites all.

Every doc stays far under 1 MB (largest: `ownership/feed` ≈ 200 KB, `signals` ≈ 100 KB, `meta/symbols` ≈ 110 KB). `symbols` lives in its own doc because `meta/latest` is read by every page and the symbol list is ~95% of its bytes, while only the search box needs it; `manager_quarter_summary` carries `sector` per row so the treemap does not need the list either. Rules: public get on browser paths only, no listing or client writes. App Check uses the optional public `VITE_RECAPTCHA_ENTERPRISE_SITE_KEY` before Firestore initialization. `securities/` is not public: CUSIPs are licensed by CUSIP Global Services, which forbids redistributing them, so a world-readable CUSIP→ticker table is exactly what we may not publish. A new top-level collection the browser reads must be added to the `firestore.rules` allow-list, or its page gets permission-denied.

### GCS layout (when `GCS_BUCKET` is set; required for the ownership pipeline)
```
raw/<cik>/<period>/infotable.xml
parquet/holdings/<period>.parquet
parquet/<table>/<period>.parquet        # one per derived table A–H
raw_ownership/<accession>.xml           # Milestone 8
parquet/ownership_filings.parquet       # Milestone 8: single all-time file = the ownership pipeline's state
raw_insider/<accession>.xml             # Milestone 17
parquet/insider_transactions.parquet    # Milestone 17: single all-time file = the insider pipeline's state
```

## Secrets and public-repo safety

The repo is PUBLIC. Follow exactly.

The three scheduled pipelines run pytest in a separate read-only job. Each runtime
job installs only the hashed runtime wheels in a fresh Python 3.12 environment.
Only the keepalive job has repository write access. It receives the JSON marker
as a base64 job output and never installs ingest dependencies.

For dependency updates, edit the direct pins in `ingest/requirements-runtime.txt`
or `ingest/requirements-tools.txt`. Local `requirements.txt` includes both.
From the repo root, rerun the uv commands in the headers of
`ingest/requirements-linux.lock` then `ingest/tools-linux.lock` (uv is only
used to regenerate locks). Use `--upgrade-package NAME` for a transitive update.
edgartools 6.7.0 brings in anyascii for transliteration and httpx2/httpcore2 for
SEC requests. The runtime lock no longer needs orjson. For new Schedule 13D/G
rows, absent aggregate shares or percentages remain null and reported zeros
remain zero. Existing log rows keep their original values because distinguishing
historical missing values from reported zeros requires the source XML.
Review changed versions and hashes before committing both locks with the pins.
CI installs the locks alongside the direct pins so conflicting versions fail.

| Name | Kind | Where | Why |
|---|---|---|---|
| `FIREBASE_SERVICE_ACCOUNT` | **secret** | GitHub Actions secret | Service-account JSON. Writes Firestore + GCS, deploys Hosting. |
| `EDGAR_IDENTITY` | **secret** | GitHub secret + `ingest/.env` | `"Your Name you@email"`. SEC requires it. Your email — never in the repo. |
| `OPENFIGI_API_KEY` | **secret** | GitHub secret + `ingest/.env` | Free key. Batch size 10 → 100. |
| `ANTHROPIC_API_KEY` | **secret**, optional | GitHub secret + `ingest/.env` | Milestone 20.5 only. Pays for the AI notes in the quarterly issue. Unset = template text only. |
| `GCS_BUCKET` | variable | GitHub variable + `ingest/.env` | Bucket name. Unset = skip archive. |
| `FIREBASE_PROJECT_ID` | variable | GitHub variable | Used by deploy. |
| `VITE_FIREBASE_API_KEY`, `VITE_FIREBASE_PROJECT_ID`, `VITE_FIREBASE_APP_ID` | variable | GitHub variables + `web/.env` | Firebase **web** config. Public by design (ships in the JS bundle). Access is controlled by `firestore.rules`. |

Rules: never print a secret; workflows use `push` / `schedule` / `workflow_dispatch` only, never `pull_request_target`; `permissions: contents: read` everywhere except `ingest.yml`, which needs `contents: write` for its keepalive commit; the service-account JSON goes to `$RUNNER_TEMP/sa.json` via an `env:` mapping; locally the key file lives **outside** the repo; `ingest.py` fails fast with a clear message when `EDGAR_IDENTITY` or credentials are missing.

Secret scan used by the AC below (the pattern is written so it does not match its own text):
```
git grep -i -E "@gma[i]l|AIza[0-9A-Za-z_-]{20}|-----BEG[I]N|private[_]key"
```

`.gitignore` (root):
```
.env
.env.*
!.env.example
*service-account*.json
*serviceAccount*.json
*-firebase-adminsdk-*.json
.firebase/
firebase-debug.log
firebase-debug.*.log
node_modules/
dist/
__pycache__/
*.pyc
.venv/
.pytest_cache/
.DS_Store
```

`firestore.rules`:
```
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    // Only single-document reads used by web/src/data.ts. No lists or client writes.
    // The Admin SDK alone reads securities/, private/ and dataset holder counts.
    match /meta/latest {
      allow get: if true;
    }
    match /datasets/{snapshot}/{collection}/{id} {
      // Older snapshots can contain raw CUSIP fallback symbols.
      allow get: if snapshot.matches('v2-[a-f0-9]{32}') &&
        ((collection == 'meta' && id == 'symbols') ||
         collection in ['managers', 'manager_quarters', 'stocks', 'stock_quarters', 'signals']);
    }
    match /ownership_issuers/{symbol} {
      allow get: if !symbol.matches('_.*') || symbol.matches('_SEC[A-F0-9]{24}') ||
        symbol.matches('_ISSUER[0-9-]{10,20}');
    }
    match /{collection}/{id} {
      allow get: if (collection == 'ownership' && id == 'feed') ||
        (collection == 'insider' && id in ['feed', 'clusters']) ||
        collection in ['ownership_investors', 'insider_issuers', 'insider_people', 'quarterly'];
    }
  }
}
```

## Manual setup (the user does these; agents cannot)

1. Firebase console → create project. Enable **Firestore** (Native mode, `us-central1`). Enable **Hosting**.
2. Project settings → General → Your apps → add a **Web app** → copy the API key, project ID, and app ID into `web/.env` and GitHub **Variables**.
3. Upgrade to **Blaze**. Create bucket `<project>-13f`. Set a **budget alert at $5**. Put the name in `GCS_BUCKET`.
4. IAM → Service accounts → create `ci-13f`. Roles: **Firebase Admin** + **Storage Object Admin**. Create a **JSON key** → paste into GitHub secret `FIREBASE_SERVICE_ACCOUNT`; keep a copy outside the repo for local runs. If Hosting deploy fails on permissions, add **Service Usage Consumer**.
5. Free OpenFIGI API key (openfigi.com) → secret `OPENFIGI_API_KEY`.
6. Secret `EDGAR_IDENTITY` = `Your Name your@email.com`.
7. Create the public GitHub repo. Push `main`. Add the secrets/variables. **Before Milestone 6.**
8. Custom domain: Firebase console → Hosting → Add custom domain → TXT + A records at your registrar.
9. One-time: `npx firebase-tools login`, then `npx firebase-tools deploy --only firestore:rules` (after Milestone 1). Run the deploy again after Milestone 20.1 adds `quarterly` to the allow-list.
10. Optional, Milestone 20.5: create an Anthropic API key (console.anthropic.com; a paid account, separate from a Claude subscription) with a low monthly spend limit → secret `ANTHROPIC_API_KEY`.

---

## Milestones

Work in order. Do not start a milestone until the previous one's AC are all checked. Each milestone has a `Status:` line the dev agent updates in this file (`not started` → `in progress` → `done <short sha>`, the sha of the milestone's main commit, set in a small follow-up `docs:` commit). Commit directly to `main` at the end of each task group with a conventional message (`docs:`, `feat:`, `fix:`, `ci:`, `test:`).

### Milestone 0 — Documentation and repo skeleton  (planning model)
Status: done 0d303cf

Tasks
1. `git init -b main`; `git config core.symlinks true`.
2. `.gitignore` (above), `LICENSE` (MIT).
3. `README.md` per the README spec. "Live site" stays `TBD` until Milestone 6.
4. `CLAUDE.md` per the CLAUDE.md spec.
5. `AGENTS.md` as a git symlink to `CLAUDE.md`. Try `cmd /c mklink AGENTS.md CLAUDE.md` first (needs the Windows symlink privilege). If Windows refuses, record it in git directly (Git Bash): `blob=$(printf 'CLAUDE.md' | git hash-object -w --stdin); git update-index --add --cacheinfo 120000,$blob,AGENTS.md; printf 'CLAUDE.md' > AGENTS.md; git config core.symlinks false`. GitHub and Linux checkouts get a real symlink; this Windows checkout shows a 1-line pointer file, which is expected. To upgrade later: enable Developer Mode, log out and in, then `git config core.symlinks true; rm AGENTS.md; git checkout -- AGENTS.md`.
6. `docs/PLAN.md` = this plan, in full.
7. Commit `docs: project plan, README, agent instructions`.

Acceptance criteria
- [x] `git ls-files` shows exactly `.gitignore LICENSE README.md CLAUDE.md AGENTS.md docs/PLAN.md`.
- [x] `git ls-files -s AGENTS.md` starts with `120000`, and `git cat-file -p <that blob>` prints `CLAUDE.md` (a real symlink on Linux/GitHub; a 1-line pointer file on a Windows checkout without the symlink privilege).
- [x] README: no sentence over ~20 words; a non-developer can follow "Set up your own copy".
- [x] CLAUDE.md has every section of its spec.
- [x] The secret scan (above) returns nothing.

### Milestone 1 — Project config, managers, signal config
Status: done 6b26006

Tasks
1. `firebase.json`:
   ```json
   { "hosting": { "public": "web/dist", "ignore": ["firebase.json", "**/.*", "**/node_modules/**"],
                  "rewrites": [{ "source": "**", "destination": "/index.html" }] },
     "firestore": { "rules": "firestore.rules" } }
   ```
2. `.firebaserc`: `{ "projects": { "default": "YOUR_PROJECT_ID" } }` (user fills in).
3. `firestore.rules` (above).
4. `ingest/funds.json` — 11 managers. Candidate CIKs are from memory: **verify every one**.
   ```json
   [
     { "cik": "1067983", "name": "Berkshire Hathaway Inc",             "short": "Berkshire",   "cluster": "Value / Quality" },
     { "cik": "1336528", "name": "Pershing Square Capital Management", "short": "Pershing",    "cluster": "Activist / Quality" },
     { "cik": "1647251", "name": "TCI Fund Management Ltd",            "short": "TCI",         "cluster": "Quality / Compounders" },
     { "cik": "1061768", "name": "Baupost Group LLC",                  "short": "Baupost",     "cluster": "Value / Event Driven" },
     { "cik": "1656456", "name": "Appaloosa LP",                       "short": "Appaloosa",   "cluster": "Macro / Value" },
     { "cik": "1536411", "name": "Duquesne Family Office LLC",         "short": "Duquesne",    "cluster": "Macro" },
     { "cik": "1135730", "name": "Coatue Management LLC",              "short": "Coatue",      "cluster": "Tech / Growth" },
     { "cik": "1167483", "name": "Tiger Global Management LLC",        "short": "Tiger Global","cluster": "Tech / Growth" },
     { "cik": "1103804", "name": "Viking Global Investors LP",         "short": "Viking",      "cluster": "Tech / Growth" },
     { "cik": "1061165", "name": "Lone Pine Capital LLC",              "short": "Lone Pine",   "cluster": "Tech / Growth" },
     { "cik": "1040273", "name": "Third Point LLC",                    "short": "Third Point", "cluster": "Event Driven / Activist" }
   ]
   ```
   Verify each: `python -c "from edgar import *; set_identity('$env:EDGAR_IDENTITY'); c=Company(CIK); print(c.name, len(c.get_filings(form='13F-HR')))"`. Name must match and count > 0. Otherwise look the manager up at `https://www.sec.gov/cgi-bin/browse-edgar?company=<name>&type=13F-HR` and use the entity that files 13F-HR. Write the verified EDGAR names into `funds.json`.
5. `ingest/signals_config.json` (above).
6. `ingest/.env.example` and `web/.env.example` with empty keys from the secrets table.
7. Commit `feat: firebase config, managers, signal config`.

Acceptance criteria
- [x] All 11 CIKs verified; names match EDGAR; each has ≥ 4 `13F-HR` filings.
- [x] `npx firebase-tools deploy --only firestore:rules` succeeds (user runs it).
- [x] `.env.example` files list every env var from the secrets table and nothing else. No `.env` committed.

### Milestone 2 — Fetch, normalize, enrich (base table)
Status: done b5e6d03

**Implementation note (deviation from spec):** edgartools 5.56.0's `holdings` DataFrame already
resolves a `Ticker` per row, and it covers foreign-domiciled-but-US-listed issuers (Chubb, ASML,
Eaton, Linde, ...) that OpenFIGI's free CUSIP mapping cannot match — OpenFIGI-only enrichment left
10.7% of rows unmapped, above the 5% AC. `fetch.edgar_ticker_hints(df)` extracts CUSIP→ticker from
the raw holdings frame; `enrich.ensure_securities(..., ticker_hints=...)` prefers that hint and
only calls OpenFIGI when a CUSIP has none. Result: 0.0% unmapped on a full 11-manager run.
`enrich.py`'s URL constants moved to `ingest/api_constants.py`.

Tasks
1. `ingest/requirements.txt`: `edgartools pandas pyarrow requests firebase-admin google-cloud-storage python-dotenv pytest`. Pin exact versions after install. Must install on Python 3.12.
2. `sectors.py` — `SIC_RANGES` (first match wins) and `sic_to_sector(sic, security_type)`: `"ETP"` → `"ETF / Fund"`, `None` → `"Unknown"`, range hit, else `"Other"`. Ranges:
   ```
   (100,999,"Other") (1000,1499,"Energy & Mining") (1500,1799,"Industrials")
   (2000,2199,"Consumer Staples") (2200,2599,"Consumer Discretionary") (2600,2699,"Materials")
   (2700,2799,"Communication") (2800,2829,"Materials") (2830,2836,"Health Care")
   (2840,2899,"Consumer Staples") (2900,2999,"Energy & Mining") (3000,3499,"Materials")
   (3500,3569,"Industrials") (3570,3579,"Technology") (3580,3669,"Industrials")
   (3670,3699,"Technology") (3700,3799,"Consumer Discretionary") (3800,3849,"Health Care")
   (3850,3999,"Consumer Discretionary") (4000,4799,"Industrials") (4800,4899,"Communication")
   (4900,4999,"Utilities") (5000,5999,"Consumer Discretionary") (6000,6799,"Financials")
   (7000,7369,"Consumer Discretionary") (7370,7379,"Technology") (7380,7999,"Consumer Discretionary")
   (8000,8099,"Health Care") (8100,8999,"Industrials")
   ```
   `# ponytail: SIC ranges are coarse; swap for a GICS source if sector accuracy matters.` Measured, not assumed: `ingest/reconcile_sectors.py` scores the table against GICS with the S&P 500 as ground truth (84.7% of 496 names; `--propose` suggests carves the evidence supports, and is currently exhausted). Single-SIC carves sit above the broad ranges, which are first-match-wins.
   ETFs and other funds are sectored from OpenFIGI's `securityType2 == "ETP"`, which wins over the SIC:
   a fund's own SIC is 6726 (investment offices), which the range table would read as Financials.
3. `fetch.py`
   - `fetch_filings(cik, quarters) -> list[Filing]`: `Company(cik).get_filings(form="13F-HR")` sorted by report period desc, take `quarters`. Ignore `13F-HR/A`.
   - `filing_rows(filing) -> tuple[period, filed_at, raw_xml: bytes | None, DataFrame]`: `.obj()` → info table. **Print `df.columns` once and map explicitly; names vary by edgartools version.**
   - `normalize(df, cik, short, period, filed_at) -> DataFrame` with base-table columns minus `symbol/ticker/sector`; `put_call` upper-cased to `PUT`/`CALL` else null; blank CUSIP dropped; duplicates summed on `(cusip, put_call)`; `value`, `shares` as int.
4. `enrich.py`
   - `openfigi_map(cusips, api_key)`: POST `https://api.openfigi.com/v3/mapping`, `[{"idType":"ID_CUSIP","idValue":c}]`, header `X-OPENFIGI-APIKEY` when set; batch 100 with key / 10 without; on 429 sleep 6 s and retry once; pick first item with `exchCode == "US"` else first; unmapped → `ticker None`.
   - `sec_ticker_to_cik(identity)`: GET `https://www.sec.gov/files/company_tickers.json`, `User-Agent: <identity>`; `TICKER → 10-digit CIK`.
   - `sec_sic(cik10, identity)`: GET `https://data.sec.gov/submissions/CIK{cik10}.json`; `(sic, sicDescription)`; `time.sleep(0.11)`.
   - `ensure_securities(db, cusips, identity, api_key, refresh="none") -> dict[cusip, dict]`: read cache, enrich missing plus whatever `refresh` asks for ("unknown" redoes Unknown entries, "all" rebuilds every one), write in batches of 400, return full map.
   - `attach(df, securities, key) -> DataFrame`: adds `ticker`, `sector`, `symbol` (`ticker` or an opaque fallback).
5. `ingest.py` (CLI only for now): args `--quarters N` (default from config), `--fund CIK`, `--dry-run`, `--refresh {none,unknown,all}`. Flow: funds → fetch → normalize → union CUSIPs → `ensure_securities` → `attach` → concatenate into the base table. Dry run prints per manager and period: row count, total value, top 10 by value with ticker/sector, PUT/CALL counts. Loads `ingest/.env` via `python-dotenv`. Exit non-zero if any manager failed, after processing the rest.
6. `test_sectors.py` (ETP / None / in-range / out-of-range) and `test_fetch.py` (`normalize` on a 6-row fixture: upper-cases put/call, merges duplicate CUSIP, drops blank CUSIP, ints).
7. Commit `feat: 13F fetch, normalize, and enrichment`.

Acceptance criteria
- [x] `cd ingest; python -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -r requirements.txt; pytest` → green.
- [x] `python ingest.py --fund 1067983 --dry-run` → Berkshire, 4 periods (latest 2026-06-30 as of Sept 2026), ~40 rows each, tickers like AAPL / BAC / AXP with non-Unknown sectors.
- [x] `python ingest.py --dry-run` → all 11 managers × 4 periods; unmapped CUSIPs < 5 % of rows. (0.0% with `--refresh-unknown` once, after the ticker-hints fix above.)
- [x] Second `--dry-run` writes 0 new `securities` docs (cache works) and finishes in < 2 min. (3.9s.)
- [x] No secret value appears in output.

### Milestone 3 — Derived tables and storage
Status: done e887713

**Implementation notes (deviations from spec):**
- `derive_all`'s output dict gained three entries not in the original table list, needed by
  `store.py` to keep `write_firestore(db, tables, funds, periods)`'s exact signature (no raw `h`
  parameter): `totals(h)` now also returns `filed_at`; `derive_all` adds `"holdings": h` (the base
  table itself, for `parquet/holdings/{period}.parquet`) and `"symbols"` (symbol→name/sector
  lookup, for the `stocks/{symbol}` doc's top-level fields).
- Firestore documents use **camelCase** field names throughout (`prevWeight`, `soldOut`,
  `mostSimilar`, ...), converted from the Python side's snake_case by `store._clean`. The plan's
  Firestore table only showed camelCase for top-level fields; this extends the convention to every
  nested object, matching normal JS/TS style for Milestone 4's `types.ts`.
- Firestore **forbids arrays nested directly inside arrays**. `signals/{period}.managerSimilarity`
  therefore stores `matrix` as `[{values: [...]}, ...]` (one row-object per manager), not `number[][]`.
- ~~A manager's "last 4 quarters" can span more than 4 *calendar* quarters in the union across all
  11 managers... This is the intended behavior, not a bug.~~ **Superseded.** It stopped being
  harmless once a manager went stale: Yale's last filing was 2025-09-30, so its own last-4 reached
  back to 2024-12-31 and dragged two quarters into the union that held Yale alone, plus a third
  holding only Yale and Pershing. They rendered as empty quarters in the period picker.
  `derive_all` now trims to the newest `quarters` periods and drops holdings outside them.

Real Firestore run confirmed live: 11 `managers`, 44 `manager_quarters`, 514 `stocks`, 5 `signals`.
`meta/latest` ≈ 27.8 KB, `signals/{latestPeriod}` ≈ 34.5 KB — both far under the 300 KB target.

**Bucket naming (deviation from Manual setup step 3):** rather than a separately-created
`<project>-13f` Cloud Storage bucket, the user enabled **Firebase Storage** in the console, which
provisions its own default bucket named `<project-id>.firebasestorage.app`. The `google-cloud-storage`
library writes to it exactly the same way (Admin SDK bypasses Firebase Storage security rules,
uses IAM — the `ci-13f` service account already has the needed role). `GCS_BUCKET` is
`form-13f-dashboard.firebasestorage.app`, not `form-13f-dashboard`. Confirmed live: 44 `raw/`
objects (11 managers × 4 filings), 57 `parquet/` objects across 14 tables, ~2.2 MB total.

Tasks
1. `derive.py` — pure functions over the base table, no I/O, each returning a DataFrame or dict exactly as specified in "Base dataset and derived tables":
   `totals(h)`, `manager_quarter_summary(h, periods)`, `manager_sector_exposure(h, periods)`, `stock_quarter_summary(mqs, managers_per_period)`, `stock_trend(sqs)`, `conviction_score(sqs, cfg)`, `consensus_tables(sqs, mqs, trend, cfg)`, `sector_rotation(mse, cfg)`, `manager_similarity(mqs)`, `options_exposure(h)`, `clusters(mqs, mse, funds)`, and `derive_all(h, funds, cfg) -> dict[str, DataFrame|dict]`.
2. `fixtures/holdings_small.csv` — 3 managers × 2 periods × 6 symbols, hand-built so every status occurs (NEW, ADDED, TRIMMED, UNCHANGED, SOLD_OUT, null for a manager missing the first period), one PUT and one CALL row, two managers with identical weights (cosine = 1.0) and one orthogonal (cosine = 0.0), one sector that rises for two managers and falls for one.
3. `test_derive.py` — asserts hand-computed expected values from the fixture for: weights and totals; every status; `change` sign and null rules; SOLD_OUT row emitted with `change = -prev_weight`; C counts and `pct_holding`; D `net_change`; consensus buys / exits membership and order; high-conviction filter; score ordering (the concentrated recent name beats the widely-held low-weight name); sector rotation counts; similarity 1.0 / 0.0; options exposure lists; cluster common holdings.
4. `store.py`
   - `write_gcs(bucket, raw_by_filing, tables)`: raw XML + one Parquet per table per period. try/except per object; log and continue.
   - `write_firestore(db, tables, funds, periods)`: builds and writes `meta/latest`, `managers/{cik}`, `manager_quarters/{cik}_{period}`, `stocks/{symbol}`, `signals/{period}` exactly as the Firestore table above. Batched (400/batch). Deletes nothing (docs are overwritten by id).
5. `ingest.py`: after the base table, call `derive_all`, then `store.write_gcs` (if bucket) and `store.write_firestore` (unless `--dry-run`). `--dry-run` also prints the top 5 rows of `consensus_buys`, `high_conviction`, `top_signals`, `sector_rotation`, and the similarity matrix.
6. Commit `feat: derived signal tables and Firestore/GCS writer`.

Acceptance criteria
- [x] `pytest` green; `test_derive.py` covers every bullet in Task 3.
- [x] `python ingest.py --dry-run` prints sensible signals for the latest period (e.g. a known crowded name shows `manager_count >= 3`). (TSM: 6 managers, AMZN: 7 managers.)
- [x] Real run (local, `GOOGLE_APPLICATION_CREDENTIALS` outside the repo): Firestore has `meta/latest` (11 managers, 5 periods — see implementation note, clusters, symbols), 11 `managers`, 44 `manager_quarters`, `stocks` for every symbol (514), 5 `signals`.
- [x] GCS has `raw/` and `parquet/` for every table and period. Bucket is `form-13f-dashboard.firebasestorage.app` (Firebase Storage's default bucket, not a separately-created `<project>-13f` bucket — see note below). 44 `raw/` objects (11 managers × 4 filings), 57 `parquet/` objects across 14 tables.
- [x] `signals/{latestPeriod}` and `meta/latest` each < 300 KB (check in console). (34.5 KB and 27.8 KB.)
- [x] Spot-check one manager in the console against a public 13F source: top holding and its weight agree within rounding. (Berkshire top holding AAPL at 22.0% weight, matches public 13F trackers.)

**Tooling addendum (post-M3, dev-only dependency):** `ruff` added to `ingest/requirements.txt` for
formatting + linting (replaces manual style review). Config in `ingest/pyproject.toml`, target
Python 3.12 (matches local and CI). Not part of the runtime pipeline; `ruff
format` / `ruff check` are run manually before commits, not wired into CI in this MVP.

### Milestone 4 — Web app shell, manager page, stock page
Status: done 09c2b68

**Implementation notes (deviations from spec):**
- shadcn's CLI has been redesigned since the plan was written: `init` now asks for a component
  library (`base`, `radix`, `aria` — chose `radix`, matching the ecosystem the plan assumed) and a
  design "preset" (`nova`, `vega`, `maia`, ...; no more literal "neutral" choice, though
  `components.json`'s `baseColor` is still `"neutral"` under the hood). Ran
  `npx shadcn@latest init -t vite -b radix -p nova -y`. `init` also auto-creates a `button.tsx`
  component; deleted it at the time since nothing in `table`, `tabs`, `badge`, `input`, `select`
  depends on it. Milestone 16C added it back deliberately (see below), with `checkbox` —
  `src/components/ui/` now holds exactly those 7.
- `meta/latest.symbols` gained a `sector` field (`{symbol, name, sector}`, was `{symbol, name}`).
  The Positions treemap needs to color 25 cells by sector, and neither `manager_quarters.positions`
  nor the old `meta.symbols` carried that — the only place sector lived was `stocks/{symbol}`,
  which would have meant up to 25 extra reads per page load. Added it to `derive_all`'s existing
  `symbols` table (already had sector) via `store.py`'s `_build_meta`; one extra field on an
  already-cached read, zero extra reads. `ingest/test_store.py` updated to assert it.
- Fixed a real bug found while building this: `signals/{period}`'s top-level keys were an
  accidental mix of snake_case (`consensus_buys`, `fastest_growing`, `sector_rotation`) and
  camelCase (`managerSimilarity`, `optionsExposure`) in `store.py`. Made fully camelCase before
  writing `types.ts` against it, so the TS contract wouldn't encode the inconsistency. Re-ran the
  real ingest to overwrite `signals/*` with corrected field names.
- Firestore's JS SDK retries a bad project/network config indefinitely and never rejects a
  `getDoc()` promise on its own — a wrong `VITE_FIREBASE_PROJECT_ID` would otherwise hang on
  "Loading…" forever instead of surfacing an error. `src/data.ts`'s `fetchDoc` now races every
  read against a 10s timeout. Found and fixed by actually testing the AC in a browser (Playwright,
  no `chromium-cli` available in this environment), not just by inspection.
- `main.tsx` uses a dynamic `import('./App')` instead of a static one specifically so the
  synchronous throw in `firebase.ts` (empty env vars) rejects an awaitable promise instead of
  crashing before React ever renders — a static import's error isn't catchable by a try/catch or
  error boundary, since ES module evaluation happens before the importing module's own code runs.
- Chart entrance animations (Recharts `Line`/`Bar`) are disabled (`isAnimationActive={false}`)
  after a Playwright screenshot briefly looked like a broken line chart — it was mid-animation,
  not a data bug, but a dense ledger-style UI shouldn't animate on every load regardless.
- `stocks/{symbol}` doc IDs and `/stock/:symbol` routes now percent-encode the symbol
  (`urllib.parse.quote(symbol, safe="")` in `store.py`, `encodeURIComponent` in `data.ts` /
  `StockLink.tsx` / `SymbolSearch.tsx`, `decodeURIComponent` in `StockPage.tsx`). A SPAC
  unit/warrant ticker with a `/` (`ABC/U`, `ABC/WS`) would otherwise split into extra Firestore
  path segments and extra route segments. Ordinary tickers are byte-for-byte unchanged, so no
  re-ingest is required for existing data.

Verified live (Playwright against the dev server, real Firestore data): treemap/sector
bars/QoQ table/positions/four lists/similar-managers all render on `/manager/1067983`; period
`Select` switching refetches and updates the total-value tile; `/stock/AAPL` shows tiles, holders,
options `<details>` groups (Reported Put Exposure correctly shows Third Point, matching the PUT
row seen in Milestone 2/3 dry runs), and both trend charts with all 4 points connected; header
search `nvd` → NVDA → Enter navigates; symbol/manager links cross-navigate both directions; 375px
viewport has zero horizontal overflow (`scrollWidth === clientWidth`); zero console errors on any
page. Both empty and non-empty-but-wrong `VITE_FIREBASE_PROJECT_ID` show a visible error message.

Tasks
1. Scaffold `npm create vite@latest web -- --template react-ts`; `npm i`.
2. Tailwind v4: `npm i tailwindcss @tailwindcss/vite`; plugin in `vite.config.ts`; `@import "tailwindcss";` at top of `src/index.css`.
3. Alias `@/*` → `./src/*` in `tsconfig.json`, `tsconfig.app.json`, and `vite.config.ts` (`resolve.alias`); `npm i -D @types/node`.
4. shadcn: `npx shadcn@latest init` (Vite, neutral, CSS variables). Then **only** `npx shadcn@latest add table tabs badge input select`.
5. `npm i firebase recharts react-router-dom`; `npm i -D vitest`; script `"test": "vitest run"`.
6. `src/firebase.ts` (init from `VITE_*`; readable error if empty). `src/types.ts` mirrors the Firestore docs. `src/data.ts`: `getMeta()`, `getManager(cik)`, `getManagerQuarter(cik, period)`, `getStock(symbol)`, `getSignals(period)` — one `getDoc` each, typed.
7. `src/format.ts` + `format.test.ts`: `money` (`$1.2B`, `$340M`, `$12K`), `pct` (`12.3%`), `pp` (`+1.1 pp`, `−0.5 pp`), `quarterLabel("2026-06-30") → "2026 Q2"`, `SECTOR_COLORS` (12 fixed), `STATUS_COLORS`.
8. Routes (`react-router-dom`): `/` → redirect `/patterns`; `/patterns`; `/managers`; `/manager/:cik?period=`; `/stock/:symbol`. `Header.tsx`: nav links + `SymbolSearch.tsx` (shadcn `Input`, filters `meta.symbols` by symbol/name substring, Enter or click → `/stock/:symbol`).
9. `ManagerPage.tsx`: header (name, cluster badge, `Select` for period); tiles: total value, positions, NEW / ADDED / TRIMMED / SOLD_OUT counts; Recharts `Treemap` of top 25 by weight colored by sector; `SectorBars.tsx` (current weight bars) + QoQ table (sector, prev, current, change); positions `Table`: symbol (link), name, weight, prev, change, `StatusBadge`; four short lists: Biggest Adds, Biggest Trims, New Positions, Sold Out; "Most similar managers" list.
10. `StockPage.tsx`: header (symbol, name, sector); summary tiles: "x / N managers own", added, trimmed, new, sold out; holders `Table` (manager link, weight, change, status); `<details>` groups for Equity Long / Reported Calls / Reported Puts with manager names; two Recharts charts from `trend`: manager count (bars) and avg weight (line).
11. Theme (`index.css` `:root` tokens): light "financial ledger" — off-white paper, near-black ink, numbers in `font-mono tabular-nums` right-aligned; semantic colors only: NEW/ADDED green, TRIMMED amber, SOLD_OUT red, PUT red, CALL blue; sectors from `SECTOR_COLORS`. Dense tables, sticky header, visible focus rings, tables inside `overflow-x-auto`. Loading / empty / error states on every page.
12. Commit `feat: app shell, manager page, stock page`.

Acceptance criteria
- [x] `src/components/ui/` contains exactly `table tabs badge input select` (+ `lib/utils.ts`).
- [x] `npm run test` green; `npm run build` zero TS errors.
- [x] `/manager/1067983` shows Berkshire: treemap, sector bars and QoQ table, positions with statuses, four lists, similar managers; period `Select` switches quarters.
- [x] `/stock/AAPL` shows the summary tiles, holders with status, options groups (may be empty), and both trend charts with 4 points.
- [x] Header search: typing `nvd` offers NVDA; Enter opens `/stock/NVDA`.
- [x] Clicking a symbol on a manager page opens the stock page; clicking a manager on a stock page opens the manager page.
- [x] At 375 px wide nothing scrolls horizontally except inside tables.
- [x] Wrong `VITE_FIREBASE_PROJECT_ID` shows a visible error, not a blank page.

### Milestone 5 — Patterns page and managers page
Status: done 175900a

**Implementation note:** `top_signals` (one of the 8 E-tables, part of `Signals`/`signals/{period}`)
is intentionally not rendered as an 11th patterns section — the task list names exactly 10
sections and `top_signals` isn't among them. The data is still computed and stored (used
elsewhere / available for later), just not given its own section here.

Verified live (Playwright against the dev server, real Firestore data): all 10 sections render on
`/patterns` under a working sticky nav + period `Select`; sector rotation bars are green for
positive / red for negative avg change, matching the table beneath; the similarity heatmap's
diagonal reads 1.00, cell hover title shows both manager names and the value, and the "most
similar" lists (computed client-side from the already-loaded matrix, no extra reads) agree with
the heatmap's own numbers; Put/Call rows expand via `<details>` into Equity Long / Reported Calls
/ Reported Puts name lists — "Reported Puts" appears, "short" does not, anywhere on the page;
`/managers` groups all 11 managers into their 8 clusters with common holdings and top sector,
including the edge cases of a single-member cluster and a manager absent from the given period.
Zero console errors on either page.

Tasks
1. `PatternsPage.tsx`: loads `signals/{latestPeriod}` (period `Select` in the header of the page); sticky in-page nav with anchors to 10 sections; each section is one small component in `pages/patterns/`:
   `ConsensusBuys`, `ConsensusExits`, `HighConviction`, `BiggestNew`, `BiggestAdds`, `BiggestTrims`, `SectorRotation` (table + horizontal bar chart of avg change, positive/negative colored), `FastestGrowing`, `ManagerSimilarity` (`Heatmap.tsx`: CSS-grid matrix with color intensity, plus "most similar" lists), `PutCallExposure` (table: symbol, equity count, calls count, puts count; `<details>` to expand manager names).
   Every symbol links to `/stock/:symbol`; every manager links to `/manager/:cik`.
2. `ManagersPage.tsx`: clusters from `meta.clusters`: label, members (links), common holdings (links), top sector.
3. Commit `feat: patterns page and managers page`.

Acceptance criteria
- [x] `/patterns` renders all 10 sections from one Firestore read (check the network tab: 1 `signals` doc + `meta`). (`meta` fetched once at app level via `MetaProvider`; `signals/{period}` fetched once per period in `PatternsPage`.)
- [x] Tables show the columns listed in "Consensus tables"; sort order matches. (Rendered in server-given order; `derive.py`/`store.py` already sort each table.)
- [x] Sector rotation bar chart colors positive and negative moves differently.
- [x] Heatmap: diagonal is 1.00; hovering a cell shows both manager names and the value.
- [x] Put/Call section: expanding a row lists manager names per group; puts are labelled "Reported Puts", never "short".
- [x] `/managers` groups all 11 managers by cluster with common holdings and top sector.
- [x] `npm run build` zero TS errors; `npm run test` green.

### Milestone 6 — CI/CD and custom domain
Status: done b47283f

**Implementation note:** local testing before the first push caught a real, latent bug:
`derive.options_exposure()` returned a columnless empty `DataFrame` when a fund/window had zero
PUT/CALL rows (`pd.DataFrame([])` has no columns at all), which crashed `store.py`'s
period/symbol indexing. This never surfaced in earlier full 11-manager runs because some manager
always had *some* options activity; it broke immediately on a single-fund real run
(`--fund 1067983`, Berkshire, zero options that quarter). Fixed by giving `options_exposure` an
explicit `columns=` list so the empty case still has the right shape; added a regression test
(`test_options_exposure_has_columns_with_zero_option_rows`).

Verified live against the real GitHub Actions runs (not just locally):
- Push of `ci: deploy...` (touches `.github/workflows/deploy.yml`, itself in the `paths` filter)
  → `Deploy` ran, green in 1m4s → `https://form-13f-dashboard.web.app/manager/1067983` confirmed
  live with real data via a Playwright screenshot, zero console errors.
- `gh workflow run ingest.yml -f dry_run=true` → green in 1m9s. Log has 44 "total value" lines
  (11 managers × up to 4 periods each). Scanned the full log for `BEGIN PRIVATE KEY` and any
  `user@domain`-shaped string: zero matches. Keepalive step correctly printed "No
  data/last_ingest.json written (dry run); skipping commit." and made no commit.
- `gh workflow run ingest.yml -f dry_run=false` → green in 1m10s (well under 30 min).
  `meta/latest.updatedAt` moved from `05:27:30` to `05:33:44`. A `chore: ingest 2026-06-30` commit
  landed on `main`, authored by `github-actions[bot]`, containing `data/last_ingest.json` with all
  11 manager short names. Confirmed via `gh run list --workflow=deploy.yml` that this commit (and
  a later docs-only push) did **not** create a new `Deploy` run — the `paths` filter holds.

**Custom domain:** the user added it (DNS records at their registrar) — not something an agent
can do. `https://13f.darren-zhu.com` is live, verified `HTTP 200`, and set as the GitHub repo's
"website" field. README no longer duplicates the URL in its own section.

Prerequisite: Manual setup 1–7 done (secrets and variables exist on GitHub).

Tasks
1. `.github/workflows/deploy.yml`: `on: push: branches: [main], paths: [web/**, firebase.json, .github/workflows/deploy.yml]` + `workflow_dispatch`; `permissions: contents: read`; checkout → `actions/setup-node@v4` (node 22, `cache: npm`, `cache-dependency-path: web/package-lock.json`) → `npm ci` + `npm run build` in `web/` with `env:` `VITE_FIREBASE_*` from `vars` → `FirebaseExtended/action-hosting-deploy@v0` (`firebaseServiceAccount: ${{ secrets.FIREBASE_SERVICE_ACCOUNT }}`, `channelId: live`, `projectId: ${{ vars.FIREBASE_PROJECT_ID }}`).
2. `.github/workflows/ingest.yml`: `on: schedule: - cron: "0 13 16 * *"` (monthly on the 16th — re-running a quarter is idempotent and catches late filers) + `workflow_dispatch` (inputs `fund`, `dry_run`); `permissions: contents: write` (needed only for task 3); `concurrency: ingest`; checkout → `actions/setup-python@v5` (3.12, `cache: pip`) → `pip install -r ingest/requirements.txt` → write secret to `$RUNNER_TEMP/sa.json` from an `env:` var → `python ingest/ingest.py` with `env:` `GOOGLE_APPLICATION_CREDENTIALS`, `EDGAR_IDENTITY`, `OPENFIGI_API_KEY`, `GCS_BUCKET` and the optional flags.
3. Keepalive: GitHub disables scheduled workflows in a public repo after 60 days without repository activity, so the workflow must create activity. On a real (non-dry) run, `ingest.py` writes `data/last_ingest.json` (`{period, ranAt, managers}`); a final workflow step commits it as `chore: ingest <period>` using the `github-actions[bot]` identity and pushes with `GITHUB_TOKEN`. Skip the commit when the file is unchanged. `deploy.yml`'s `paths` filter already ignores `data/**`, so this commit does not trigger a deploy.
4. Commit `ci: deploy on push and monthly ingest`. Push.
5. User adds the custom domain (Manual setup 8). Set it as the GitHub repo's "website" field. Commit `docs: live site link`.

Acceptance criteria
- [x] Push to `main` → deploy green → `https://<project>.web.app` shows live data.
- [x] Ingest "Run workflow" with `dry_run=true` → green; log has 11 manager summaries and **no** secret values (search the log for `BEGIN PRIVATE KEY` and `@`).
- [x] Ingest with `dry_run=false` → green; `meta/latest.updatedAt` changed; run time < 30 min.
- [x] Custom domain serves the site over HTTPS. `https://13f.darren-zhu.com` verified `HTTP 200`.
- [x] `deploy.yml` has `permissions: contents: read`; `ingest.yml` has `permissions: contents: write` and nothing more; no `pull_request_target` anywhere.
- [x] After a real run, a `chore: ingest <period>` commit containing `data/last_ingest.json` appears on `main`, and it did not trigger a deploy.

### Milestone 7 — Docs sync and final check
Status: done b2e018d

Tasks
1. Re-read `README.md` and `CLAUDE.md` against what was built; fix any command or path that changed. Split any sentence over ~20 words.
2. Mark every milestone `done <sha>` in `docs/PLAN.md`.
3. Commit `docs: sync docs with implementation`.
4. *(Added on request)* `docs/ARCHITECTURE.md` — two Mermaid diagrams (system design: GCP/GitHub Actions; data flow: fetch → enrich → derive → store → display), plain-language explanation under each. Linked from `README.md`'s "How it works" and `CLAUDE.md`'s intro.

**Findings from the re-read (fixed):**
- `CLAUDE.md` said "quarterly ingest cron" — the real cron (`0 13 16 * *`, Milestone 6) is monthly. Fixed.
- `CLAUDE.md`'s Commands block didn't mention `ruff format` / `ruff check` (added post-Milestone-3 tooling). Added.
- `ingest/derive.py` is 439 lines, over the "~300 lines, split before it grows past that" convention. Left as one file and documented as a deliberate exception in `CLAUDE.md`: "Where logic lives" already requires all signal math in one auditable file, and splitting it would fragment 11 tightly-related pure functions across a package for no real readability gain.
- README itself needed no fixes — already accurate (verified against real file paths/commands) and every sentence checked in under ~20 words.

**Verification (not just proofreading):**
- Fresh `git clone` into a scratch directory, then ran the exact README commands for both `ingest` (venv, `pip install -r requirements.txt`, `pytest` — 26 passed) and `web` (`npm install`, `npm run build`, `npm run test` — 10 passed) with **no `.env` file present**. Both succeed; `ingest.py --dry-run` and `npm run dev` additionally need real secrets, which the README already says to fill in first.
- `git log -p` piped through the secret-scan pattern: zero matches. Also ran a broader manual check (the user's real email domain isn't Gmail, so the prescribed pattern alone wouldn't have caught a leak of it) for the literal email and any `user@domain` shape across the whole history, excluding known-safe noise (`@pytest.fixture`, `noreply@`, font/package files): zero real matches, only the README's own placeholder text `your@email.com`.

Acceptance criteria
- [x] A fresh clone + README alone gets a new user to a running local dashboard. (Mechanically verified for every step that doesn't require live secrets; the remaining steps are gated on secrets the README already tells the user to fill in.)
- [x] `git log -p | Select-String -Pattern "@gma[i]l|AIza[0-9A-Za-z_-]{20}|-----BEG[I]N|private[_]key"` returns nothing.
- [x] All milestone AC boxes in `docs/PLAN.md` are checked. Milestone 6's custom-domain AC was the
  user's action (DNS at their registrar); done, checked in this follow-up commit.

### Milestone 8 — 13D/13G Ownership Monitor  (planned by the planning model; built by the dev model)

Sub-milestones 8.1 → 8.7 are sequential. Contract: section J, the Firestore table, and the GCS layout above. Decisions (locked by the user): all `SCHEDULE 13D`/`13D/A` universe-wide + `SCHEDULE 13G`/`13G/A` from roster managers only; structured-XML filings only (from `start_date` 2024-12-18); daily cron in a separate `ownership.yml`; known activist = roster `cluster` contains "Activist"; `funds.json` `aliases` for firms filing under several CIKs; GCS parquet is the state; priority kept (minimal, not configurable); no new dependency.

**Verified facts — do not re-derive, do not deviate without asking** (checked live against EDGAR and the installed edgartools source):
- `edgartools==5.56.0` parses these forms: `edgar/beneficial_ownership/schedule13.py` → `Schedule13D`, `Schedule13G` with `.issuer_info{cik, name, cusip}`, `.reporting_persons[]{cik, name, aggregate_amount, percent_of_class, type_of_reporting_person}`, `.items.item4_purpose_of_transaction` (13D only), `.event_date` (a `MM/DD/YYYY` string — normalise to ISO), `.is_amendment`, `.has_structured_data`, `.total_shares`, `.total_percent` (already max over persons, excluding "aggregate excludes certain shares" rows; `0.0` when no persons → `null`). It has a classmethod that builds the object from an XML string (`parse_xml`); if that name differs, use whichever exists — stop and ask if none does.
- `edgar.get_filings(form=[the four form names], filing_date="YYYY-MM-DD:YYYY-MM-DD", amendments=True)` → `Filings`; `.to_pandas()` has `form, company, cik (int), filing_date, accession_number`. The index lists each filing **once per associated CIK** (subject company + every filer): 54 rows ↔ 27 unique accessions in a live check. **Dedupe on accession.** The surviving row's `cik` may be the subject company, so **never use the index row / `filing.cik` as the filer.**
- `Schedule13D.parse_xml` does not read `headerData`. Parse `headerData/filerInfo/filer/filerCredentials/cik` (the filer), `headerData/previousAccessionNumber`, and `formData/coverPageHeader/amendmentNo` yourself from `filing.xml()` with `xml.etree.ElementTree` and the `{*}` namespace wildcard.
- `filing.xml()` is one HTTP request (the submission `.txt`); `filing.obj()` calls it internally. **Never call `filing.homepage_url` / `filing.homepage`** (extra request). URL = `https://www.sec.gov/Archives/edgar/data/{int(filer_cik)}/{accession without dashes}/{accession}-index.html`.
- `Filing(cik=int, company=str, form=str, filing_date=str, accession_no=str)` is a public constructor — rebuild filings from the deduped rows.
- Only the lead reporting person reliably has a CIK; the 13G cover has none — 13G filer identity is the header filer CIK.
- Volumes: ~2,600 13D-family index rows per quarter incl. duplicates → roughly 7-10K unique filings since 2024-12-18 → backfill 20-40 min at SEC's 10 req/s; daily ≈ 30-50 filings. Firestore free tier = 20K writes/day → write only touched docs.
- Reuse: `enrich.ensure_securities(db, cusips, identity, api_key, refresh, ticker_hints)` + `enrich.attach`; invert `enrich.sec_ticker_to_cik(identity)` (`{cik10: ticker}`, first ticker wins) to build `ticker_hints = {cusip: ticker}` from `issuer_cik` so the backfill barely touches OpenFIGI. `store._clean`, `store._records`, `store._commit_in_batches` are imported as-is (`test_store.py` already does). `ingest.py` exposes `load_funds`, `load_config`, `init_firestore` — import them; **no** `clients.py`. Web patterns: `useAsyncData`, `useSortableRows`, `SideBadge`/`StatusBadge`, `AsyncStates`, `format.ts`; `firestore.rules` needs no change (blanket public read).
- Mirror `derive.py`: no prior data ⇒ `null`, never `NEW`.

Refactors decided: (1) CLAUDE.md "Where logic lives" becomes two files (`derive.py` for 13F, `ownership_derive.py` for 13D/13G) — done in 8.7; (2) `funds.json` optional `aliases` — done in 8.1; (3) ownership TS types go in `web/src/ownershipTypes.ts` so `types.ts` stays under 300 lines. Rejected: extracting a `clients.py`; renaming `store.py` helpers; merging 13D/13G fields into `stocks/` docs (the monthly 13F `batch.set` would wipe them).

#### Milestone 8.1 — Contract, config, aliases
Status: done 7993e30

Tasks
1. This section, section J, the Firestore/GCS rows, the config block, the Reuse line, the Skipped lines, and the repo-layout tree in this file.
2. `ingest/signals_config.json`: the `"ownership"` block shown under J.
3. `ingest/funds.json`: `"aliases"` on Elliott (`1791786`; aliases `1048445` Elliott Management Corp, `904495` Elliott Associates L.P., `937611` Elliott International L.P.) and Icahn (`921669`; aliases `1412093` Icahn Capital LP, `1413902` Icahn Capital Management LP, `1164756` Icahn Institutional Services LLC, `1317365` Icahn Management LP). The field is optional everywhere else.
4. `CLAUDE.md` "Adding a manager": one sentence on `aliases` and how the dry run finds them.
5. Commit `docs: plan milestone 8 — 13D/13G ownership monitor`.

Acceptance criteria
- [x] This file contains "### J. Ownership (13D/13G)", three `ownership*` rows in the Firestore table, two `ownership` lines in the GCS layout, and Milestones 8.1–8.7.
- [x] `python -c "import json; print(sorted(json.load(open('ingest/signals_config.json'))['ownership']))"` prints the 7 keys.
- [x] `python -c "import json; print({f['short']: f['aliases'] for f in json.load(open('ingest/funds.json')) if f.get('aliases')})"` prints exactly Elliott and Icahn.
- [x] `pytest ingest` green (27 passed; nothing else changed).

#### Milestone 8.2 — Fetch and parse (`ownership_fetch.py`)
Status: done a86a51d

**Implementation note:** `Schedule13D.parse_xml`/`Schedule13G.parse_xml` return a plain `dict`
"ready for the constructor," not an instance — `parse_filing` builds the real object
(`schedule_cls(filing=dummy_filing, amendment_number=None, **parsed)`) to reuse edgartools' own
`total_percent`/`total_shares` (verified: max over non-excluded reporting persons, `0.0`/`0` when
none — mapped to `None` here). The constructor requires a `filing` object but nothing read
afterward depends on its fields, so a placeholder `edgar.Filing(0, ...)` is used. edgartools' own
`amendment_number` comes from regex on the form *name* ("Amendment No. 9" text), which the bare
EDGAR form string never carries — confirms `header_fields`'s own XML-header parsing is required,
not redundant. `event_date` returns raw `MM/DD/YYYY`; normalized to ISO in `_iso_date`.

Tasks
1. `ingest/ownership_fetch.py` (≤ 160 lines):
   - `FORMS = ["SCHEDULE 13D", "SCHEDULE 13D/A", "SCHEDULE 13G", "SCHEDULE 13G/A"]`; `FILING_COLUMNS` = the J base-table columns, in order.
   - `roster_ciks(funds) -> dict[str, str]`: every roster CIK and alias (unpadded string, e.g. `"921669"`) → roster CIK.
   - `list_filings(funds, since: str, until: str) -> pd.DataFrame`: one `get_filings(form=FORMS, filing_date=f"{since}:{until}", amendments=True)`; `.to_pandas()`; `drop_duplicates("accession_number")`; keep rows whose form starts with `SCHEDULE 13D`, or starts with `SCHEDULE 13G` and `str(cik)` is in `roster_ciks`. Output columns `accession, form_raw, filing_date, cik, company`.
   - `to_filing(row) -> edgar.Filing` via the public constructor.
   - `header_fields(xml: str) -> tuple[str | None, int | None, str | None]` = `(filer_cik 10-digit, amendment_no, previous_accession)`; missing → `None`.
   - `parse_filing(xml: str, form_raw: str, accession: str, filed_at: str, company: str, cfg: dict) -> dict | None`: choose `Schedule13D`/`Schedule13G` by `form_raw`; `None` when `not obj.has_structured_data`; map to `FILING_COLUMNS`: `form` = `"13D"`/`"13G"`, `is_amendment = form_raw.endswith("/A")`, ISO `event_date`, `filer_cik` from `header_fields` (fallback: first reporting person with a CIK; else `None` → the caller skips the row with a warning), `reporting_ciks` zero-padded to 10, `investor_name` = the reporting person whose CIK equals `filer_cik`, else the first person, else `company`; `pct`/`shares` from `total_percent`/`total_shares` with the `0.0`-and-no-persons → `None` rule; `purpose` = `items.item4_purpose_of_transaction[:purpose_max_chars]` for 13D else `None`; `url` from `filing_url`. `ticker`/`sector`/`symbol` are attached later by `enrich.attach`, not here.
   - `filing_url(filer_cik: str, accession: str) -> str`.
   - `fetch_rows(listed: pd.DataFrame, cfg) -> tuple[list[dict], dict[str, str], int]` = `(rows, raw_xml_by_accession, failed_count)`; per-filing `try/except` → print a warning and continue; `xml() is None` counts as failed.
2. Fixtures `ingest/fixtures/ownership_13d.xml` and `ownership_13g.xml`: real structured filings trimmed to essentials (keep `headerData`, `coverPageHeader`, all `reportingPersons`, `item4`; drop addresses/signatures; ≤ ~80 lines each). Source: EDGAR `primary_doc.xml` of Elliott's Triple Flag `SCHEDULE 13D/A` accession `0000919574-26-004169` (filer `0001791786`, `amendmentNo` 3, previous `0000902664-23-002314`, `percentOfClass` 64.7, `aggregateAmountOwned` 133241535, issuer `0001829726`, CUSIP `89679M104`, event 06/30/2026) and Elliott's Pinterest `SCHEDULE 13G` accession `0000919574-26-005513` (`classPercent` 5.8, 28,000,000 shares, issuer `0001506293`, CUSIP `72352L106`).
3. `ingest/test_ownership_fetch.py` (no network): `header_fields` on the 13D/A → `("0001791786", 3, "0000902664-23-002314")`; on the 13G → `("0001791786", None, None)`; `parse_filing` on the 13D/A → `form == "13D"`, `is_amendment`, `pct == 64.7`, `shares == 133241535`, `issuer_cik == "0001829726"`, `cusip == "89679M104"`, `event_date == "2026-06-30"`, `url.endswith("0000919574-26-004169-index.html")`; on the 13G → `form == "13G"`, `pct == 5.8`, `purpose is None`; the 13D fixture with its `reportingPersons` block removed → `pct is None`; `roster_ciks` maps an alias to its roster CIK. `list_filings` is untested (network) — say so in a one-line comment.
4. `ruff format .`, `ruff check .`, `pytest`.

Acceptance criteria
- [x] `pytest ingest/test_ownership_fetch.py` green (6 tests); the test file contains none of `get_filings`, `requests`, `http`.
- [x] In `ingest/`: `python -c "from ownership_fetch import header_fields; print(header_fields(open('fixtures/ownership_13d.xml').read()))"` prints `('0001791786', 3, '0000902664-23-002314')`.
- [x] `ownership_fetch.py` was 160 lines here; 159 after Milestone 8.4's `filing_date` type fix (see that milestone's implementation note). `ruff check` clean.
- [x] Manual, network: `list_filings(funds, '2026-09-01', '2026-09-02')` returned 28 rows, all accessions unique, forms `{'SCHEDULE 13D/A': 21, 'SCHEDULE 13D': 6, 'SCHEDULE 13G': 1}`.

#### Milestone 8.3 — Derive (`ownership_derive.py`)
Status: done a86a51d

**Implementation notes:**
- `funds.json` CIKs/aliases are unpadded ("1791786"), but real `filer_cik`/`reporting_ciks`
  are zero-padded 10-digit strings ("0001791786") straight from the XML header — a naive
  dict lookup would never match. `_unpad()` normalizes both sides before comparing;
  `investor_cik` output stays in the unpadded form throughout (roster and non-roster alike),
  matching the existing `/manager/:cik` convention.
- `reporting_ciks` arrives as a real Python list from the live pipeline but as a
  `|`-joined string when round-tripped through a CSV fixture; `_as_list()` accepts either,
  as specified.

Tasks
1. `ingest/ownership_derive.py` (≤ 170 lines; pure — DataFrame in, DataFrame out; imports only pandas/numpy/stdlib):
   - `investor_map(funds) -> dict[str, dict]`: roster CIK and alias → `{cik, name, short, cluster}`.
   - `events(filings, funds, cfg) -> pd.DataFrame`: canonicalise the investor (header filer CIK first, then any reporting CIK), sort by `(investor_cik, cusip, filed_at, amendment_no.fillna(0), accession)`, per-timeline `shift` for `prev_pct`, `prev_form`, `prev_accession_in_log`, apply the J rules 1-8 in order, then `change_pp`, `is_roster`, `is_activist`, `priority`. Output columns = `FILING_COLUMNS` + `event, prev_pct, change_pp, prev_accession_in_log, is_roster, is_activist, priority, short, cluster`.
   - `stakes(events, cfg) -> pd.DataFrame`: last row per timeline; `is_current`.
   - `recent(events, n) -> pd.DataFrame`.
   - `derive_all(filings, funds, cfg) -> dict` with keys `filings, events, stakes, recent`.
2. `ingest/fixtures/ownership_small.csv` (~16 rows, columns = `FILING_COLUMNS`; `reporting_ciks` as a `|`-joined string, split in `events`) covering: initial 13D → `NEW`; amendment with no prior → `null`; null `pct` → `null`; 13G then 13D on one issuer → `SWITCHED_TO_13D`; drop below 5 → `EXITED`; re-entry after an exit → `NEW`; +2.9 → `INCREASED`; −0.8 → `DECREASED`; Δ 0.05 → `UPDATED`; a row whose `reporting_ciks` contains `0001048445` (Elliott alias) → `is_roster`, `is_activist`, `investor_cik == "1791786"`, `short == "Elliott"`; a 13G `NEW` → `MEDIUM`; a 13D `NEW` → `HIGH`; a same-day initial + `/A` pair ordered by `amendment_no`.
3. `ingest/test_ownership_derive.py`: `test_every_event_occurs` (all six named events present and ≥ 2 nulls), one test per rule-order pair (2 vs 4, 4 vs 5, 6 vs 7), `test_alias_canonicalises_to_roster_cik`, `test_priority_table`, `test_stakes_is_current`, `test_recent_orders_newest_first`, `test_events_does_not_mutate_input`.
4. `ruff format .`, `ruff check .`, `pytest`.

Acceptance criteria
- [x] `pytest ingest` green (43 passed); `test_ownership_derive.py` has 10 tests.
- [x] `ownership_derive.py` is 133 lines; every function typed; no `print`; no `firebase`, `edgar`, or `google` imports.
- [x] `derive_all` on the fixture shows event counts `{'NEW': 5, 'INCREASED': 2, None: 2, 'SWITCHED_TO_13D': 1, 'DECREASED': 1, 'UPDATED': 1, 'EXITED': 1}` — all 6 named kinds plus null ≥ 2.

#### Milestone 8.4 — Store, CLI, dry run (`ownership_store.py`, `ownership.py`)
Status: done a86a51d

**Implementation notes (real bugs found by the live AC checks, not by unit tests):**
- `edgartools`' `to_pandas()` returns `filing_date` as a `datetime.date` object, not a string.
  It flowed unconverted into every `filed_at` value and crashed Firestore's encoder on the
  first real write (`TypeError: Cannot convert to a Firestore Value ... datetime.date`).
  Fixed at the source in `ownership_fetch.list_filings`: `.astype(str)` right after
  `to_pandas()`, so every downstream consumer can assume `filed_at` is always a plain string.
  This is exactly the gap the plan flagged: `list_filings` has no unit test (network-only),
  so this surfaced only on the real run, as intended.
- `reporting_ciks` is a real Python `list` on a fresh fetch, but comes back as a
  `numpy.ndarray` after a GCS parquet round-trip — `_as_list`'s original `isinstance(value,
  list)` check missed it, silently stringifying the array (`"['0002106951']"`) and then
  crashing `_unpad`'s `int()` call on the second real run (which reads state back from GCS).
  Fixed by checking `hasattr(value, "__iter__")` instead of the narrower `list` check, which
  handles list, ndarray, and any other array-like uniformly. A regression test
  (`test_reporting_ciks_survives_a_parquet_round_trip`) round-trips a real DataFrame through
  `to_parquet`/`read_parquet` and asserts the pre-fix type failure would have fired.
- The stale GCS state written by the failed first real-write attempt (before either fix) was
  deleted before retrying — it was never served (`ownership/feed` was confirmed absent both
  before and after), so this was pre-launch cleanup, not a data-loss risk.
- `pd.concat([state, new_df])` on an empty `new_df` (the common case once caught up — a daily
  run with 0 new filings) raised a `FutureWarning` about all-NA column dtypes. `ownership.py`
  now skips the concat entirely when there's nothing new to merge.

Tasks
1. `ingest/ownership_store.py` (≤ 170 lines): `STATE_BLOB = "parquet/ownership_filings.parquet"`, `RAW_PREFIX = "raw_ownership/"`; `read_state(bucket) -> pd.DataFrame | None`; `write_state(bucket, filings, raw_by_accession)` (raw XML per new accession, then the whole parquet; per-object `try/except` + `logger.exception` like `store.write_gcs`); `build_feed(tables, cfg) -> dict`; `build_issuer_docs(tables, cfg, only_symbols: set | None) -> dict[str, dict]`; `build_investor_docs(tables, funds, cfg, only_ciks: set | None) -> dict[str, dict]` (shapes exactly as the Firestore table; `events` = newest `max_events_per_doc`; `None` filter = all); `write_firestore(db, feed, issuer_docs, investor_docs) -> int` (write count; paths `ownership/feed`, `ownership_issuers/{quote(symbol, safe='')}`, `ownership_investors/{cik}`; `store._commit_in_batches`).
2. `ingest/ownership.py` (≤ 170 lines), CLI `--dry-run`, `--since`, `--until`, `--rebuild`:
   1. `load_dotenv`; `cfg = load_config()["ownership"]`; `EDGAR_IDENTITY` guard in `ingest.py`'s style; `edgar.set_identity`; `funds = load_funds()`; `db = init_firestore()`; `GCS_BUCKET` **required** — `ERROR: GCS_BUCKET is required for the ownership pipeline`, return 1.
   2. `state = read_state(bucket)`; `since = args.since or (max(state.filed_at) − refetch_overlap_days days) or cfg["start_date"]`; `until = args.until or today (UTC)`.
   3. `listed = list_filings(funds, since, until)` minus accessions already in `state`.
   4. `rows, raw, failed = fetch_rows(listed, cfg)`; print `fetched N new filings (M failed)`.
   5. `ticker_hints` from the inverted `sec_ticker_to_cik`; `securities = ensure_securities(db, new cusips, identity, api_key, False, ticker_hints)`; `attach` (runs in dry-run too — it is a cache, as in `ingest.py`).
   6. `filings = concat(state, new)`; `tables = derive_all(filings, funds, cfg)`.
   7. Dry run prints: the window; new-row counts by `event` and by `priority`; top-15 filers by filing count; **unmatched filers whose `investor_name` contains a roster `short` (case-insensitive)** with their `filer_cik`; the 20 newest events as a table. **Writes nothing** — no GCS, no Firestore (unlike `ingest.py`; the parquet is state and must not advance on a dry run).
   8. Real run: `write_state`, then `write_firestore(feed, issuer docs for touched symbols, investor docs for touched CIKs)`; `--rebuild` passes `None` filters. Print the write count. Exit 1 if `failed > 0`, else 0.
3. `ingest/test_ownership_store.py`: builders on `derive_all` of the CSV fixture — feed events newest first and ≤ `recent_events`; issuer doc keyed `quote(symbol, safe="")` for an unresolved symbol; `only_symbols` filters; the Elliott-alias investor doc has `isRoster`, `isActivist`, `short == "Elliott"`; every doc survives `json.dumps` after `_clean` (no NaN).
4. `ruff format .`, `ruff check .`, `pytest`; then `python ownership.py --dry-run --since 2026-08-25` (network, no writes).
5. Commit 8.2-8.4 together: `feat: 13D/13G ownership pipeline`.

Acceptance criteria
- [x] `pytest ingest` green (50 passed); the 13F tests are untouched.
- [x] `ownership_store.py` (121), `ownership.py` (140) each ≤ 170 lines (`ownership_fetch.py` 159, `ownership_derive.py` 133 after this milestone's fixes); `ruff format --check .` and `ruff check .` clean; `print` only in `ownership.py`.
- [x] `python ownership.py --dry-run --since 2026-08-25` printed 152 new filings, event counts incl. `NEW` and `UPDATED`, the unmatched-filer list, and wrote nothing (confirmed via direct Firestore/GCS checks: `ownership/feed` absent, state blob absent).
- [x] `python ownership.py --since 2026-08-25 --until 2026-09-03` (real) created `ownership/feed` (152 filings, 269 docs written); the HIGH event for Greenlight Ventures / NXL (pct 5.6, shares 1,385,246, eventDate 2026-08-18, issuer Nexalin Technology Inc.) verified byte-for-byte against the filing's own `primary_doc.xml` on sec.gov.
- [x] Running that real command again printed `0 new filings` and `counts.filings` stayed at 152.

#### Milestone 8.5 — Workflow and backfill
Status: done fe71f57

**Implementation note (a third real bug, found by the backfill itself):** the first backfill
attempt fetched all 9,485 filings successfully but crashed on `sorted(new_df["cusip"].unique())`
— some real filings (notes, other non-standard securities) legitimately carry no CUSIP at all,
and `sorted()` can't compare `None` to `str`. This never appeared in any smaller local check (a
5-day sample of 70 filings had zero such rows) — it only showed up at the ~9K-filing scale of a
full historical backfill. Fixed with a new `ownership._enrich` helper: rows with no CUSIP get an
issuer-scoped fallback symbol (`"_ISSUER" + issuer_cik`, or the accession number if even
`issuer_cik` is missing) instead of going through the CUSIP-keyed `securities/` cache. The crash
happened before any write, so no cleanup was needed before retrying. The backfill itself took
53m28s (over the plan's 20-40 min estimate, still well inside `timeout-minutes: 120`).

Real run numbers: backfill fetched 9,485 new filings (0 failed), wrote 5,972 docs; combined with
the 152 filings from Milestone 8.4's local run, final state is **9,637 filings, 3,230 investors,
2,802 issuers**, spanning exactly 2024-12-18 to 2026-09-03. Rebuild wrote 6,033 docs in ~1 min. A
plain default run (simulating the daily cron) completed in 33s with 1 write (just `ownership/feed`
— 0 new filings, as expected once caught up).

Tasks
1. `.github/workflows/ownership.yml`: copy `ingest.yml`; name `Ownership`; `schedule: - cron: "0 11 * * *"` (after EDGAR's nightly index rebuild); `workflow_dispatch` inputs `dry_run` (boolean, default false), `since`, `until` (strings), `rebuild` (boolean, default false); `permissions: contents: read`; `concurrency: ownership`; `timeout-minutes: 120`; run `python ingest/ownership.py` with the flags built the same bash way; **no keepalive/commit step** (the 13F job's monthly commit keeps the repo's schedules alive); same secrets and `GCS_BUCKET` var.
2. Commit `ci: daily 13D/13G ownership ingest`; push.
3. `gh workflow run ownership.yml -f dry_run=true -f since=2026-08-25` → green; read the log.
4. Backfill explicitly (8.4's local real run already wrote state from 2026-08-25): `gh workflow run ownership.yml -f since=2024-12-18 -f until=2026-08-24`; expect 20-40 min. If it times out, split by quarter with `since`/`until` — merges are idempotent.
5. `gh workflow run ownership.yml -f rebuild=true` once, so every issuer/investor doc reflects full history.

Acceptance criteria
- [x] `ownership.yml` has `permissions: contents: read`, `concurrency: ownership`, no commit step, no `pull_request_target`; `ingest.yml` is unchanged.
- [x] Dry-run workflow green (`33s`); its log has the dry-run summary and no `BEGIN PRIVATE KEY` or `user@domain` strings.
- [x] Backfill green (after the CUSIP fix, `53m28s`); `ownership/feed.counts.filings` = 9,637 (≥ 5,000) and `counts.issuers` = 2,802 (≥ 1,500); earliest `filed_at` = `2024-12-18` exactly.
- [x] Rebuild green with a printed write count of 6,033 (< 15,000).
- [x] A default manual run (simulating the daily cron) was green in 33s with 1 write (< 300).

#### Milestone 8.6 — Web
Status: done c78bdaa

**Implementation notes:**
- `pct`/`changePp` on the ownership docs are already whole-number percent (`64.7`, not
  `0.647`), unlike the 13F pipeline's `weight`/`change` fields, which are 0-1 fractions —
  `format.ts`'s `pct()`/`pp()` would have multiplied by 100 a second time. Added dedicated
  `pctLabel`/`changePpLabel` in `ownership.ts` instead of reusing the 13F formatters.
- `chromium-cli` (the `run` skill's recommended driver) isn't installed in this environment.
  Used `npx playwright` directly against an isolated scratch npm project instead — same
  fallback the project's own Milestone 4 notes describe. Full flow verified against real
  production Firestore data: 0 console errors, deep-link filter/query restoration confirmed,
  routing correctly sends a non-roster investor (`/investor/2152782`, Greenlight Ventures) and
  a roster one (`/manager/1791786`, Elliott) to their respective pages. `page.goto({waitUntil:
  'networkidle'})` never resolved — Firestore's SDK keeps a long-poll channel open, a
  documented `run`-skill gotcha — switched to `waitUntil: 'load'` plus explicit
  `waitForSelector`.
- Found and fixed a real 16px horizontal overflow at 375px on `/ownership`: `Tabs` (first use
  of that shadcn component anywhere on the site — it was unused before this milestone) is a
  flex item that won't shrink below its 7-tab content width without `min-w-0`; `overflow-x-
  auto` alone doesn't help a flex item still sized by content. Fixed with `min-w-0
  overflow-x-auto` on the `Tabs` wrapper.
- Manager-page spot check confirmed exactly: Elliott / Triple Flag (`TFPM`) 64.7%, 13D,
  "1 ownership filing since the 2026 Q2 13F". Stock-page spot check confirmed exactly:
  `/stock/PINS` shows Elliott at 5.8%, 13G, under Major Shareholders.

**Post-milestone fix (`041aef8`) — the stock page dead-ended for 13D/G-only issuers.** The
spot checks above both used stocks a tracked manager also holds, which hid the problem:
`/stock/:symbol` was gated entirely on the 13F doc, so the 2,177 of 2,802 ownership issuers
(78%) that no tracked manager holds rendered "Stock not found" — `MajorShareholders` never got
a chance to run, even with the issuer's name, sector, holders and events already in Firestore.
`StockPage` now reads both docs and renders whichever exist; `MajorShareholders` takes the
issuer as a prop so the page still does one read per doc. Of those issuers, 267 have no usable
ticker: companies acquired or delisted during the backfill window (Endeavor Group, EnLink,
BurgerFi, Kezar, Bridge Investment) are gone from SEC's `company_tickers.json`, so enrichment
falls through to OpenFIGI, which answers with a London listing code (`0C3`, `0E41`, `2KZ0`).
Those pages now lead with the issuer's real name from the filing plus a note that no ticker
matched, rather than the bare code. New pure helper `isUnresolvedSymbol` in `web/src/ownership.ts`
(letters-only = resolved; a digit or `_` prefix = not), safe because zero `stocks/` doc ids
contain either. `# ponytail: a delisted-ticker source (or yfinance) could resolve these properly;
the issuer name is the honest stopgap.`

Tasks
1. `web/src/ownershipTypes.ts` (new; `types.ts` stays untouched and under 300 lines): `OwnershipEventKind = 'NEW' | 'INCREASED' | 'DECREASED' | 'EXITED' | 'SWITCHED_TO_13D' | 'SWITCHED_TO_13G' | 'UPDATED' | null`, `OwnershipForm = '13D' | '13G'`, `OwnershipPriority = 'HIGH' | 'MEDIUM' | 'LOW'`, `OwnershipEvent`, `OwnershipStake`, `OwnershipFeed`, `OwnershipIssuer`, `OwnershipInvestor`, `OwnershipFilter = 'all' | '13d' | '13g' | 'new' | 'increased' | 'decreased' | 'activists'` — fields exactly as the Firestore table.
2. `web/src/data.ts`: `getOwnershipFeed()`, `getOwnershipIssuer(symbol)` (`encodeURIComponent`), `getOwnershipInvestor(cik)`.
3. `web/src/ownership.ts` (pure): `filterEvents(events, filter, query)` (query matches `symbol`, `issuerName`, `investorName`, case-insensitive), `eventLabel(e)` (`"NEW 13D"`, `"INCREASED"`, `"SWITCHED TO 13D"`, `"—"` for null), `EVENT_COLORS`, `FORM_COLORS`, `investorHref(e)` (`/manager/{cik}` when `isRoster`, else `/investor/{cik}`). `web/src/ownership.test.ts` in the `format.test.ts` style: every tab, a query match, a label per kind, both hrefs.
4. `web/src/components/ownership/`: `FormBadge.tsx`, `EventBadge.tsx` (the `SideBadge` pattern), `EventsTable.tsx` (props `events`, `hideInvestor?`, `hideIssuer?`; `useSortableRows` keyed on `filedAt`; columns Filed · Investor (link) · Ticker (link to `/stock/:symbol`) · Form · Event · Own % · Change (pp) · SEC (external, `rel="noopener noreferrer"`); `HIGH` rows get a left accent border; `purpose` in a native `<details>` like `OptionsGroups`), `StakesTable.tsx`.
5. `web/src/pages/OwnershipPage.tsx`: `useAsyncData(getOwnershipFeed)`; three `StatTile`s from the rows (filings in the 7 days up to `lastFiledAt`, `NEW` 13Ds, activist entries); `Tabs` with the seven filters; `Input` search; `EventsTable`; `?filter=` and `?q=` in the URL via `useSearchParams` (the `?period=` pattern).
6. `web/src/pages/InvestorPage.tsx`: `useAsyncData(getOwnershipInvestor(cik))`; header (name, cluster `Badge`, "13F profile" link to `/manager/:cik` when `isRoster`); "Current stakes" (`StakesTable`); "Filings" (`EventsTable hideInvestor`).
7. `web/src/components/stock/MajorShareholders.tsx`: `StockPage` adds a second `useAsyncData(getOwnershipIssuer(symbol))` and renders a "Major Shareholders (13D/G)" `<section>` after "Holders" (`StakesTable` + `EventsTable hideIssuer`); nothing when the doc is null.
8. `web/src/components/manager/OwnershipFilings.tsx`: `ManagerPage` adds a second `useAsyncData(getOwnershipInvestor(cik))` **outside** the `mqState.data` block; a callout "{n} ownership filings since the {quarterLabel(latest)} 13F" (`n` = events with `filedAt > manager.periods.at(-1)`), then `StakesTable` + `EventsTable hideInvestor`; nothing when null.
9. `App.tsx`: routes `/ownership`, `/investor/:cik`; `Header.tsx` `NAV_LINKS` + `{ to: '/ownership', label: 'Ownership' }`.
10. `npm run lint`, `npm run test`, `npm run build`, `npm run dev` click-through. Commit `feat: ownership feed, investor page, 13D/G sections`; push (deploy runs).

Acceptance criteria
- [x] `npm run test` green: 30 passed incl. 19 in `ownership.test.ts`; `npm run build` and `npm run lint` clean (only pre-existing warnings, none new); no `any`, no `console.log`; every new file ≤ 120 lines; `types.ts` unchanged at 253 lines.
- [x] `/ownership` fires the same Firestore request count on load as after clicking a tab and typing a search query (verified via network request count — no extra reads on interaction); `?filter=13d&q=elliott` restores the active tab on load.
- [x] From the feed: a `HIGH` row's investor link correctly routes non-roster to `/investor/:cik` (verified: Greenlight Ventures → `/investor/2152782`) and roster to `/manager/:cik`.
- [x] `/manager/1791786` shows Elliott / TFPM (Triple Flag) at 64.7%, 13D, with "1 ownership filing since the 2026 Q2 13F"; `/stock/PINS` shows Elliott at 5.8%, 13G, under Major Shareholders — both confirmed by screenshot and text content, exact match.
- [x] `/stock/AAPL` (13F-only, no ownership doc) shows no Major Shareholders section and no console error.
- [x] At 375 px, `/ownership` and the investor page both measured 0px horizontal overflow (found and fixed a real 16px overflow from `Tabs` — see implementation notes).
- [x] Deploy green (`33840214083`); live site returns HTTP 200 on `/ownership` and `/investor/:cik`.

#### Milestone 8.7 — Docs sync
Status: done c0ed9d4

Tasks
1. `CLAUDE.md`: "Where logic lives" → 13F signal math in `ingest/derive.py`, 13D/13G event math in `ingest/ownership_derive.py`, thresholds for both in `signals_config.json`; Commands + `python ownership.py --dry-run`; the `print()` exception covers `ingest.py` and `ownership.py`; new "13D/13G gotchas": only `SCHEDULE 13D/G` (structured, from 2024-12-18), never `SC 13D/G`; the index lists a filing once per associated CIK — dedupe by accession and never treat the index CIK as the filer; filer CIK, amendment number and previous accession come from the XML `headerData`; `total_percent` is a max, not a sum; amendments **are** the data (the opposite of the 13F `13F-HR/A` rule); no prior filing in our log ⇒ event `null`, never `NEW`; a dry run must not write state; `GCS_BUCKET` is required; write only touched docs (20K writes/day).
2. `README.md`: new section after "Managers tracked" — **Ownership filings (13D and 13G)** in the house style: what a 13D is, what a 13G is, the 5% rule, why a 13D matters more, events start on 2024-12-18, only tracked managers' 13G are shown, one line per event kind. Add `/ownership` and `/investor/:cik` to "How it works".
3. `docs/ARCHITECTURE.md`: add the ownership chain to both diagrams.
4. This file: set 8.1-8.7 `Status: done <sha>`, check every box, extend "Verification (end to end)" with the ownership dry run, the feed page, and the daily workflow.
5. Commit `docs: milestone 8 — 13D/13G ownership monitor`.

Acceptance criteria
- [x] Every sentence in the new README section is ≤ ~20 words (checked by hand, longest is 15 words); a non-developer can tell 13D (activist) from 13G (passive) after reading it.
- [x] `CLAUDE.md` no longer says all signal math lives in `derive.py` — "Where logic lives" now splits 13F (`derive.py`) from 13D/13G (`ownership_derive.py`).
- [x] Fresh clone (scratch dir): `pytest ingest` → 50 passed; `npm run test` → 30 passed; both with no `.env` present.
- [x] `git log -p` piped through the secret-scan pattern → 0 matches.
- [x] All 8.x boxes in this file are checked.

**Stop and ask the user when (Milestone 8):** the installed edgartools cannot build `Schedule13D`/`Schedule13G` from an XML string; `get_filings` returns zero rows for a window that should have filings, or the form names differ from `FORMS`; the dry run's unmatched-filer print shows a roster manager under a CIK not in `aliases` (report, do not guess); any Firestore/GCS permission error, or a run's write count above 15,000; the backfill exceeds 120 minutes even split by quarter; a parsed value contradicts the SEC page during a spot-check (ask before "fixing"); anything seems to need a new dependency.

## Milestones 9-16 — accuracy, explainability, usability (external review, 2026-09-08)

Source: a product/documentation review of commit `4851a08` (`_darren/13f-dashboard/13f-dashboard-improvement-milestones.md`). Findings F1-F9 below; 9-13 are the core release, 14-16 are follow-on features. Same rules as above: one milestone at a time, every box checked before the next, `Status:` updated in a follow-up `docs:` commit.

| ID | Finding | Entry point | Verified status |
|---|---|---|---|
| F1 | Equity weights divide by a total that includes option rows, distorting equity conviction. | `derive.py`: `totals`, `manager_quarter_summary`, `manager_sector_exposure` | confirmed |
| F2 | 13F amendments and split adjustment are deferred; a split reads as buying. | `fetch.py`, `derive.py`, this file | confirmed (deliberate; see "Skipped on purpose") |
| F3 | Conviction Score is per-quarter relative to the max raw score; the UI does not explain the scale. | `derive.py`: `conviction_score`; Patterns | confirmed |
| F4 | README overgeneralizes 13D/13G deadlines and 13G eligibility. | `README.md` | confirmed |
| F5 | README says a 13F dry run writes nothing, but it writes the securities cache and GCS archives. | `ingest.py`, `enrich.py`, `ingest.yml` | confirmed |
| F6 | Ownership feed is capped at 300 events; the 7-day count is anchored to the newest filing, not now. | `signals_config.json`, `OwnershipPage.tsx` | confirmed |
| F7 | `EXITED` means "fell below 5%", not "sold everything". | `ownership_derive.py`, `ownership.ts`, `README.md` | confirmed |
| F8 | Share-change status sits beside weight change with no explanation of why they can disagree. | `PositionsTable`, `HoldersTable` | confirmed |
| F9 | README has no demo/screenshots; methodology is buried in this plan. | `README.md` | confirmed |

### Milestone 9 — Baseline verification and honest claims  (M0)
Status: done 2f16eed

Tasks
1. Record the reviewed commit and the F1-F9 verdicts in the table above (done as part of this milestone's planning commit).
2. `README.md` ownership section: initial 13D within 5 business days, 13D amendments within 2 business days, 13G deadlines depend on filer category (QII / passive / exempt) and trigger. Link the SEC fact sheet. Stop implying every 13D is an activist campaign and every 13G filer is a quiet retail-style holder.
3. Threshold wording: "more than 5% of a covered class" where the initial reporting requirement is described.
4. Rename the user-facing `EXITED` label to `Below 5%`. Keep the internal `EXITED` identifier (a rename would rewrite every stored event doc for no gain).
5. Make both dry runs read-only against remote state: `ingest.py --dry-run` skips the `securities/` cache write-back and `write_gcs`. `ownership.py --dry-run` already does. Update CLI help, `ingest.yml`'s `dry_run` description, README, and tests.
6. New `docs/METHODOLOGY.md`: definitions, denominators, score scale, event labels, and the standing limitations (no split adjustment, no 13F-HR/A, relative score). Link it from README and from this plan.

Acceptance criteria
- [x] F1-F9 verdict table above is filled in against the current commit with file evidence.
- [x] README states the 5-business-day initial 13D deadline, the 2-business-day amendment deadline, and that 13G deadlines depend on filer category, with a current SEC link.
- [x] A 6%-to-4% event renders `Below 5%` and nowhere claims zero shares.
- [x] `test_ingest.py` proves `--dry-run` calls neither `ensure_securities`' batch commit nor `write_gcs`, with a cache miss and `GCS_BUCKET` set.
- [x] A non-dry run still writes the cache, GCS, and Firestore (existing tests stay green).
- [x] `docs/METHODOLOGY.md` exists, is linked from README, and lists the open limitations as open.

### Milestone 10 — Equity-only weights and a documented score  (M1)
Status: done f188918

Tasks
1. `totals()` returns `total_value` (the filing total, all rows, kept for reconciliation) **and** `equity_value` (sum of `put_call.isna()` and `kind == "EQUITY"` rows).
2. `manager_quarter_summary` and `manager_sector_exposure` divide by `equity_value`. Notes and warrants stay in the table (`kind` already marks them) but leave the denominator and the conviction math. ETFs/funds read `EQUITY` and stay in — documented, not silently.
3. Option-underlying value is never called premium, invested capital, or delta-adjusted exposure. `options_exposure` keeps its own numbers.
4. Add `methodology_version` to `signals_config.json`, carry it through `derive_all`, publish it as `meta/latest.methodologyVersion`, and show it in the footer. **Not** a mixing guard: `derive_all` recomputes every period in one run from the fetched filings, so a published dataset is single-version by construction and there is nothing to compare against. Add a guard only if per-quarter incremental publishing ever lands.
5. UI copy: weights are a share of the *reported equity portfolio*, not AUM.
6. Score formula unchanged. `docs/METHODOLOGY.md` documents its inputs, the per-quarter normalization, and that 100 is "highest raw score this quarter", not a probability.

Acceptance criteria
- [x] Fixture: equities at 60 and 40 plus a CALL row of 900 → weights 0.60 and 0.40.
- [x] Eligible equity weights sum to 1.0 within tolerance; a zero-equity manager yields no division by zero.
- [x] A NOTE and a WARRANT row appear in `manager_quarter_summary` but do not change any weight.
- [x] Both `total_value` and `equity_value` are stored and distinguishable in the UI.
- [x] `stock_quarter_summary`, `high_conviction`, `sector_rotation`, and `conviction_score` all consume the equity denominator.
- [x] Score docs state the per-quarter relative scale; one hand-checked score fixture reproduces its components.
- [x] Migration note in this file names the affected Firestore docs and says a full re-ingest is required.

**Migration (methodology v1 → v2).** Every published weight changes, so this is a full rewrite, not a patch. Affected docs: `manager_quarters/{cik}_{period}` (`positions[].weight/prevWeight/change`, `sectors[].weight/prevWeight/change`, new `equityValue`), `stocks/{symbol}` (`latest.avgWeight/medianWeight/maxWeight/holders[]`, `trend[]`, `score`), `signals/{period}` (every E/F/G table), `meta/latest` (new `methodologyVersion`). GCS Parquet under `parquet/**` is rewritten the same way. Procedure: one `python ingest.py` over the full `quarters` window — `derive_all` recomputes every period from the fetched filings, and `write_firestore` publishes the docs, so no separate backfill is needed. Publication now uses an immutable dataset and a final pointer switch (see Publication recovery). `securities/` and `raw/**` are untouched. Run `--dry-run` first and compare a known manager's top weights against the same manager's filing: an option-heavy book should move the most.

### Milestone 11 — Splits, identifier changes, 13F-HR/A  (M2)
Status: done 17b1ec3 + 01d0e85

Tasks
1. `ingest/corporate_actions.json`: `{cusip, symbol, effective_date, ratio, direction, source}`. Data, not inference — a big share delta alone never creates an entry.
2. `derive.py` adjusts prior-quarter shares by any action effective between the two report dates. Both reported and adjusted share counts stay on the row.
3. Ticker renames map through CUSIP, which is already the join key. Distinct share classes keep distinct CUSIPs and stay separate. **This needed no code**: the `securities/` cache is keyed by CUSIP and holds one current ticker per security, so every quarter of a renamed ticker resolves to the same symbol and a rename cannot read as a sell plus a buy. Locked with a test rather than built.
4. `fetch.py` accepts `13F-HR/A`: a restatement replaces that (cik, period) snapshot; an additive amendment unions its rows. Keep every accession; ingesting the same accession twice changes nothing.
5. A holding first disclosed by an amendment is labeled as newly *disclosed*, not newly *acquired*.

Acceptance criteria
- [x] 2-for-1 split with unchanged economics → `UNCHANGED`, not `ADDED`; reverse split → not `TRIMMED`.
- [x] Split plus a real 10% increase → `ADDED` with the 10% intact after adjustment.
- [x] A ticker rename keeps one continuous position; two share classes stay two rows.
- [x] A share jump with no corporate-action entry is flagged unverified, not silently adjusted.
- [x] Fixtures cover: original, restatement, additive amendment, duplicate ingest.
- [x] Re-running the same accessions is idempotent.
- [x] Amendment-disclosed holdings carry a disclosure label and no invented trade date.

### Milestone 12 — Explanations, provenance, freshness  (M3)
Status: done c010ee0 + e1dcf25

Tasks
1. Help text next to every signal heading and ambiguous column. Explain shares-vs-weight explicitly (a position can be `ADDED` while its weight falls, because the rest of the book grew more).
2. Expandable detail on ranked signal rows: qualifying managers, the threshold, the score components.
3. 13F drill-downs link the source filing (accession → EDGAR), the report period, and amendment status.
4. Three separate timestamps: report period, filing date, last successful pipeline run — per pipeline, 13F and ownership independent. The refresh time is stated once, in the `FilingLag` bar that renders on every page, rather than repeated per view.
5. Per-quarter manager coverage, naming missing or stale filers. Missing is never rendered as zero.
6. Ownership headline counts computed over the full event population with an explicit UTC clock and date window, not over the truncated feed.

Acceptance criteria
- [x] An `ADDED` row with a negative weight change is explainable from adjacent help text, and the numeric share change is shown.
- [x] `Avg Weight` and every other average names its population.
- [x] Every consensus row reveals its qualifying managers and rule; a score traces to its inputs.
- [x] A holding links to its source filing(s), aliases and amendments included.
- [x] Report period, filing date, and refresh time are visibly distinct.
- [x] Coverage distinguishes "no filing" from "zero holdings".
- [x] Frozen clock 8 days after the newest filing → "last 7 days" reads 0.
- [x] Counts stay right when the matching population exceeds the feed limit, and each states its range.
- [x] A load failure shows an error, never "no holdings".

### Milestone 13 — README, user guide, first-run experience  (M4)
Status: done 96047c3 (375 px browser verification completed 2026-09-08)

Tasks
1. Top of README: live demo link, two screenshots, purpose in one sentence, three concrete questions the site answers.
2. Split the docs: `README.md` (users + self-hosting), `docs/METHODOLOGY.md` (definitions and limits), `docs/PLAN.md` (implementation history only).
3. Document coverage, manager selection, cadence, and limits. "Consensus" means consensus among the tracked roster.
4. Walk the four flows: find a consensus stock, inspect holders, compare changes, verify a filing.
5. Patterns page gets a compact intro and a short notable-changes strip above the full tables. Existing restrained design stays.
6. Self-hosting: runtime versions, env var names, first ingest, ownership backfill, validation commands, each with an unambiguous working directory.

Acceptance criteria
- [x] README opens with demo link, real screenshots, purpose, three questions.
- [x] Coverage/limits/methodology are findable without reading milestone history.
- [x] Self-hosting separates web preview, ingest, ownership backfill, and deploy.
- [x] The "one read per page" claim is corrected to match what the frontend actually does.
- [x] First Patterns viewport explains the product and routes into notable changes and full tables.
- [x] Loaded Patterns verified at 375 px with Chrome/Playwright and deterministic filing fixtures: cards and tables render, no page overflow, native disclosure opens from the keyboard. Verified 2026-09-08.
- [x] Examples match the new denominator, dry-run behavior, and labels.

### Publication recovery — prerequisite to Milestone 14
Status: done 721f5f2

Priority agreed 2026-09-08: recovery, Milestone 14, Milestone 15, then 16A only.
13F publishes immutable `datasets/{datasetId}/{collection}/{document}` documents, including
`meta/symbols` and `meta/holder_counts`. `meta/latest.datasetId` switches only after every
document succeeds. The browser pins that dataset for its session; old clients can read legacy
paths until reloaded. Existing legacy documents remain during migration. Successful and partial
snapshots are retained until the next successful publish, which then keeps the newest 3 (the new
one included, so tabs left open across an ingest still resolve) and deletes the rest,
`store.prune_datasets` (2026-09-25). A partial snapshot sorts oldest and goes first.
No publication on a failed manager fetch; `--fund` is preview-only (`--dry-run`).
Ownership publishes issuer/investor documents, then the feed, then advances its GCS checkpoint.

- [x] A failed 13F write leaves the published pointer unchanged; retry matches an uninterrupted run.
- [x] Ownership retry republishes affected pages after a failure and advances state only on success.
- [x] Readers resolve all 13F documents and ownership holder counts through the published dataset.

### Milestone 14 — Historical stock views and CSV export  (M5)
Status: done d1d99e3

Stock, manager, and pattern links preserve `period`. Stock history uses one document per
stock-quarter, and `stocks/{symbol}` is no longer *published* with a `latest` copy — one publisher
of the holder table, so the two can never disagree. The reader still **reads** `latest` as a
fallback; see "Legacy stock latest" below.
`signals/{period}.filings` lists that quarter's source filings for export provenance.
CSV exports cover all rows of each displayed research table (ranked tables keep their published
top-N scope), with period, source accessions, tracked coverage, and methodology version on every row.
Coverage travels as counts (`universeManagers`, `managersFiled`, `managersMissing`), not as rosters:
these are constant for the whole export, and spelling out 34 CIKs twice per row buried the data under
more boilerplate than data. Provenance columns trail the data columns, and a provenance value that is
undefined is omitted rather than exported as an empty column. Data columns are sorted, not first-seen:
rows of one table do not all carry the same fields — a NEW position has no `prevWeight` — so first-seen
order made the layout depend on which row sorted first. Nested details are JSON cells; spreadsheet
formula prefixes are escaped. No export dependency.

- [x] Quarter selector on stock pages, quarter in the URL, restored on reload.
- [x] Missing quarter → explicit unavailable state, never current-quarter substitution.
- [x] The 13D/13G section stays separately dated.
- [x] CSV export of visible research tables, carrying period, accessions, coverage scope, methodology version.
- [x] Export scope stated; all matching rows by default; correct quoting and formula-prefix escaping.

### Milestone 15 — Watchlists and change digest  (M6)
Status: done 9385b40

`/watchlist` stores stocks/managers and their latest report baseline in localStorage. Saving a
name establishes its baseline; opening the watchlist on a later visit compares report snapshots.
The digest records one entry per changed report, with the pipeline's position counts, source
filing links, and a link to that quarter. A same-quarter revision is labeled separately from a
new quarterly report; methodology-version changes are labeled recalculations. Stable SHA-256
fingerprints ignore refresh timestamps so reruns cannot duplicate entries. Reload checks the
latest published dataset. Storage failure leaves the watchlist usable for the current session.

- [x] `localStorage` watchlists for stocks and managers, no auth, persist across reload.
- [x] First use sets a baseline instead of flagging all history as new.
- [x] Each event appears once; reruns do not duplicate.
- [x] Corrections and methodology recalcs are labeled apart from real position changes.
- [x] Entries link to the stock/manager page and the source filing.
- [x] Local-only persistence is explained and unavailable storage degrades gracefully.
- Outbound email/push stays out of scope; it needs a consent design first.

### Milestone 16 — Consensus filtering and ownership research  (M7)
Status: 16A done a9b0ac4; 16B deferred by user

16A uses manager checkboxes/style selection and a minimum-manager threshold, encoded in
the URL (Milestone 16C restyled these controls; the URL contract is unchanged). Custom subsets
load the selected `manager_quarters` documents and recompute all
Patterns tables using `web/src/subsetSignals.ts`; positions/statuses remain pipeline-derived.
Published `signals/{period}.config` supplies `consensusMinManagers`, `highConvictionMinWeight`,
`highConvictionMinManagers`, `sectorMoveThreshold`, `topN`, and `score` constants (camelCase).
`manager_quarters.priorPositions[{symbol, period, held}]` records the last earlier observation of
each equity symbol for that manager, including sold-out observations, so filtered holder-count
trends retain their original missing-history semantics. Full-universe and subset fixtures compare
browser results against Python. Default all-manager views keep their existing one-document read.
Custom filtering requires a full re-ingest to publish config and priorPositions; older datasets
show an explicit unavailable message. The browser-only-rendering rule has this one exception.

16A — manager/style subset filters:
- [x] A subset recomputes counts, averages, thresholds, and scores; it does not just hide rows.
- [x] Selected universe and threshold are visible and shareable.
- [x] Empty and under-threshold subsets show explicit states.
- [x] Selecting everything reproduces the published numbers (parity fixture).
- The CLAUDE.md exception and this contract are updated before implementing browser subset aggregation.

16B — ownership pagination and purpose changes:
- [ ] Events past the 300-row feed are reachable; stable ordering, no gaps or dupes at boundaries.
- [ ] Filters and ranges apply to the full query scope while paging.
- [ ] Purpose summaries cite accessions and supporting text.
- [ ] Missing prior text → "comparison unavailable", never "purpose unchanged".
- [ ] Summary failure leaves deterministic ownership data usable.

### Milestone 16C — Control layer for the research surface  (M8)
Status: done baf5629

Milestones 14-16A added actions — watch a name, export a table, check for updates, drop a name —
and rendered every one of them as an underlined text link, because the 5 allowed shadcn
components contained no action primitive. Underlined text is the site's convention for
*navigation*, so the research surface offered no visual difference between "go to this stock" and
"write to your browser storage".

`button` and `checkbox` are added as the 6th and 7th shadcn components, via
`npx shadcn@latest add`. Neither brings a new npm dependency: `radix-ui`,
`class-variance-authority` and `lucide-react` are already installed. (The CLI writes
`import { cn } from "cn"` and installs an unrelated `cn` package; repoint that import at
`@/lib/utils` and uninstall it — it does this on every add.)

The shadcn neutral tokens in `index.css` (`--background`, `--foreground`, `--border`, `--input`,
`--muted`, `--primary`, `--ring`, …) are mapped onto the site's own paper/ink palette, so every
shadcn primitive — including the existing table, input and select — draws the warm `--color-line`
hairline instead of a cold grey one. Semantic colour is unchanged: `--destructive` is `--color-put`
and `--ring` is `--color-call`, matching the global `*:focus-visible` outline.

- [x] Watch, export, refresh and remove read as controls, not as links.
- [x] A saved watch states what clicking will do, and its accessible name states the action.
- [x] Export confirms in place, since a download leaves no trace in the page.
- [x] Watchlist items and digest entries carry kind and change-type badges.
- [x] Empty states are composed, not a bare sentence.
- [x] The research universe panel states its scope, and its style control reflects the selection
      rather than resetting to a placeholder after every pick.
- [x] The 34 manager checkboxes are sorted by style and carry it as a per-row label, flowing in
      CSS columns so uneven style sizes leave no gaps.
- [x] No new npm dependency; `package.json` and `package-lock.json` unchanged.

### Legacy stock latest

Removed 2026-09-25. `stock_quarters/` shipped in Milestone 14, and every full ingest since then
has published it along with every other Milestone 9-16 field (`config`, `priorPositions`,
`filings`, `coverage`, `raw`/`scorePeak`, the ownership `headline`, ...). A browser pins the
dataset `meta/latest` points at when the page loads, and the current one (2026-09-16) carries
all of them, so the `stocks/{symbol}.latest` fallback in `StockPage` and `useWatchlist`, the
unprefixed-path fallback in `data.ts` and `store.read_holder_counts`, and the "field may be
missing" branches were dead code. They are gone, and those fields are typed required.

Fields added after that ingest stay optional until a full ingest publishes them: Milestone 18's
`meta/latest.copyability`, `manager_quarters.options` and `stock_trend.impliedPrice`.

### Deployment order for publication recovery and Milestones 14-16A

1. Deploy the updated web reader first. It supports both legacy paths and dataset IDs.
2. Run a full 13F ingest (no `--fund`) to publish `stock_quarters`, signal config, and prior positions.
3. Run ownership normally; it reads holder counts from the published dataset and checkpoints after publishing.
4. Reload the browser to pin the new dataset. Old datasets remain available to already-open sessions.

Local verification: 130 Python tests, 51 web tests, production build, and browser checks at 375 px.
The browser exercised historical navigation/reload, missing quarters, CSV downloads, watchlist
persistence/deduplication/revisions/methodology changes/blocked storage, and manager/style filters,
thresholds, empty universes, reload, and scoped exports. No remote ingest or deployment was run.

### Release verification (Milestones 9-13)
- Run `pytest` in `ingest`, `npm run test` and `npm run build` in `web`. Report the real commands and outcomes.
- For 10-12, diff representative before/after outputs and explain the expected change.
- Document recomputation order before publishing a changed contract; never let the UI mix methodology versions.
- Browser-check every changed flow. Feature milestones 14-16 do not gate the core release.

---

---

## Milestone 17 — Insider transactions (Form 4)  (planned by the planning model; built by the dev model)

Sub-milestones 17.1 → 17.8 are sequential. Contract: **section K**, the `insider_*` rows in the
Firestore table, and the `insider` lines in the GCS layout. Build one at a time; do not start the
next until every AC box of the current one is checked.

**Handoff status (2026-09-09): Milestone 17 complete.** 17.1-17.8 all done (see each
sub-milestone's `Status:` line and notes for shas and measured numbers) -- ingest
(`insider_fetch.py`/`insider_derive.py`/`insider_store.py`/`insider.py`, `insider.yml`, a full
real backfill live in production Firestore/GCS) and web (`/insiders`, the stock page section, the
`/insider/:cik` person page) both shipped. Daily write volume is measured and safely under
budget; no config cut was needed. Full suite green throughout: 161 ingest tests, 77 web tests,
production build and lint clean.

Decisions (locked): universe = issuers held by ≥ `universe_min_holders` tracked managers at the
latest 13F quarter, read from `meta/holder_counts`; forms `4` and `4/A` only (not 3, not 5); a
separate daily `insider.yml`; GCS parquet is the state, exactly as for ownership; no new Python or
npm dependency; no new shadcn component beyond the 7 already installed.

**Verified facts — do not re-derive, do not deviate without asking** (checked live against EDGAR
and `edgartools==5.56.0` on 2026-09-09):
- `Form4.parse_xml(xml)` returns a **`Form4` object**, not a dict. `Form4.from_xml(xml)` is broken —
  it does `cls(**cls.parse_xml(content))` and raises `TypeError: argument after ** must be a
  mapping, not Form4`. **Call `parse_xml`.** (Same shape of trap as `Schedule13D` in Milestone 8.2,
  where `parse_xml` returned a dict instead.)
- `o.issuer` → `Issuer(cik='0000824142', name='AAON, INC.', ticker='AAON')` — zero-padded CIK, and
  **a ticker is present**, so Form 4 needs no CUSIP lookup.
- `o.reporting_owners` → list of `Owner` with `.cik` (zero-padded), `.name`, `.is_director`,
  `.is_officer`, `.is_ten_pct_owner`, `.officer_title`.
- `o.aff10b5_one` → `bool | None`, the Rule 10b5-1 cover checkbox. Live sample of 12 filings:
  11 `False`, 1 `True`. `edgar.ownership.core.detect_10b5_1_plan(footnotes_text)` exists as a
  footnote-text fallback — use it only when `aff10b5_one is None`, and keep the result distinguishable
  from the filed checkbox.
- `o.period_of_report` is **`None`** — do not use it. Transaction dates come from the rows.
- `o.to_dataframe()` columns: `Transaction Type, Code, Description, Shares, Price, Value, Date,
  Form, Issuer, Ticker, Insider, Position, Remaining Shares`. `Value` is `None` for a zero-price
  row (a gift). **`Transaction Type` mislabels code `A` as `Derivative_Purchase` — key on `Code`.**
- `edgar.get_filings(form=['4'], filing_date='YYYY-MM-DD:YYYY-MM-DD')` → `.to_pandas()` with
  `form, company, cik (int), filing_date, accession_number`. **Live volume: 1,705 index rows / 830
  unique accessions in one day; 6,336 rows / 3,052 accessions over 6 trading days.**
- The index lists a filing **once per associated CIK** — the issuer's own row is present alongside
  each reporting owner's. So filtering `df[df.cik.isin(issuer_ciks)]` **before** `drop_duplicates`
  selects exactly our universe's filings and costs one listing request. Do it in that order.
- Scoped volume, measured: 10 mega-cap issuers produced 22 accessions over 6 trading days (~0.37
  per issuer per day, and 4 of the 10 filed none). A ~600-symbol universe should land near
  100-200 filings/day; **17.5 measures it for real before the cron is enabled.**
- Reuse as-is: `ingest.load_funds/load_config/init_firestore/step_summary/counts_line`,
  `store.read_holder_counts`, `store._clean/_records/_commit_in_batches`,
  `enrich.sec_ticker_to_cik`. Web: `useAsyncData`, `useSortableRows`, `SortableTableHead`,
  `ColorBadge`, `StatTile`, `Explain`, `CsvExport`, `AsyncStates`, `format.ts`, `useSearchParam`.
  `firestore.rules` needs no change (blanket public read).

Naming, so nothing collides with the 13D/13G pipeline: Python `insider.py`, `insider_fetch.py`,
`insider_derive.py`, `insider_store.py`; Firestore `insider/feed`, `insider_issuers/{symbol}`,
`insider_people/{cik}`; web `insiderTypes.ts`, `insider.ts`, `pages/InsiderPage.tsx`,
`pages/InsiderPersonPage.tsx`, `components/insider/*`; workflow `.github/workflows/insider.yml`.

#### Milestone 17.1 — Contract, config, docs
Status: done f314052

Tasks
1. This section, section K, the three `insider_*` Firestore rows, the two `insider` GCS lines, the
   Decisions row, the architecture diagram branch, and the repo-layout entries — all in this file.
2. `ingest/signals_config.json`: an `"insider"` block with exactly the 10 keys named at the end of
   section K. Defaults: `start_date` `"2025-09-01"`, `universe_min_holders` `1`,
   `min_open_market_value` `100000`, `cluster_min_insiders` `3`, `cluster_window_days` `90`,
   `first_buy_lookback_days` `365`, `recent_trades` `300`, `max_trades_per_doc` `500`,
   `refetch_overlap_days` `3`, `footnote_max_chars` `300`.
3. `CLAUDE.md`: a "Form 4 gotchas" section — the code table from section K in one line per rule,
   `parse_xml` not `from_xml`, key on `Code` not `Transaction Type`, the universe comes from
   `meta/holder_counts` and a missing map is an error not an empty universe, and never sum planned
   and discretionary sales.
4. Commit `docs: plan milestone 17 — Form 4 insider transactions`.

Acceptance criteria
- [x] This file contains "### K. Insider transactions (Form 4)", three `insider_*` rows in the
      Firestore table, two `insider` lines in the GCS layout, and Milestones 17.1–17.8.
- [x] `python -c "import json; print(sorted(json.load(open('ingest/signals_config.json'))['insider']))"`
      prints the 10 keys.
- [x] `CLAUDE.md` has a "Form 4 gotchas" section naming `P`, `S`, `A`, `M`, `F` and `aff10b5_one`.
- [x] `pytest` and `npm run test` still green; nothing else changed.

#### Milestone 17.2 — Fetch and parse (`insider_fetch.py`)
Status: done 76337ed

Tasks
1. `ingest/insider_fetch.py` (≤ 200 lines):
   - `FORMS = ["4", "4/A"]`; `TRANSACTION_COLUMNS` = the section K columns, in order.
   - `universe_ciks(holder_counts: dict[str, int] | None, ticker_to_cik: dict[str, str], cfg) -> tuple[set[int], dict[str, str]]`:
     raise `ValueError` when `holder_counts is None`; else the issuer CIKs (as `int`, to match the
     index column) for symbols with `n >= universe_min_holders`, plus the `{cik10: symbol}` map for
     symbol resolution.
   - `list_filings(issuer_ciks: set[int], since: str, until: str) -> pd.DataFrame`: one
     `get_filings(form=FORMS, filing_date=f"{since}:{until}")`; `.to_pandas()`; **filter on
     `cik.isin(issuer_ciks)` first, then `drop_duplicates("accession_number")`**. Columns
     `accession, form_raw, filing_date, cik, company`.
   - `parse_filing(xml, form_raw, accession, filed_at, company, symbol_by_cik, cfg) -> list[dict]`:
     `Form4.parse_xml`; one output row per `to_dataframe()` row; `[]` (not `None`) when the filing
     has no transactions; `is_amendment = form_raw.endswith("/A")`; `code` from `Code`;
     `aff10b5_one` from the object; `footnotes` truncated to `footnote_max_chars`; `symbol` by the
     section K resolution order; `url` via `filing_url` (reuse the ownership formula, issuer CIK).
     A filing with several reporting owners emits its rows once **per owner**; a filing with none is
     skipped with a warning.
   - `fetch_rows(listed, symbol_by_cik, cfg) -> tuple[list[dict], dict[str, str], int]` — same
     contract and per-filing `try/except` as `ownership_fetch.fetch_rows`.
2. Fixtures `ingest/fixtures/insider_form4_buy.xml`, `insider_form4_planned_sale.xml`,
   `insider_form4_award_and_tax.xml`: real filings trimmed to essentials (keep `issuer`,
   `reportingOwner`, `nonDerivativeTable`/`derivativeTable`, `aff10b5One`, footnotes; drop
   signatures and addresses; ≤ ~90 lines each). The third must contain both an `A` and an `F` row so
   the "an award is not a purchase / withholding is not a sale" tests have real input.
3. `ingest/test_insider_fetch.py` (**no network**): the buy fixture → one row, `code == "P"`,
   `kind` untouched here, `shares`/`price`/`value` correct, `symbol` from the map, owner booleans;
   the planned-sale fixture → `code == "S"` and `aff10b5_one is True`; the award/tax fixture → two
   rows with codes `{"A", "F"}`; a fixture with `reportingOwner` removed → `[]` and a warning;
   `universe_ciks(None, ...)` raises; `universe_ciks` honours `universe_min_holders`. State in a
   one-line comment that `list_filings` is untested because it needs the network.
4. `ruff format .`, `ruff check .`, `pytest`.

Acceptance criteria
- [x] `pytest ingest/test_insider_fetch.py` green; the file contains none of `get_filings`,
      `requests`, `http`.
- [x] `insider_fetch.py` ≤ 200 lines; `ruff check` clean.
- [x] `python -c "from insider_fetch import parse_filing"` style check: parsing the award/tax
      fixture yields rows whose `code` values are exactly `{"A", "F"}`.
- [x] Manual, network, recorded in the milestone notes: `list_filings({320193, 789019}, d, d)` for
      one recent trading day returns only accessions whose issuer is Apple or Microsoft.

**Manual network check (2026-09-08):** `list_filings({320193, 789019}, "2026-09-03", "2026-09-03")`
returned exactly one row -- accession `0001140361-26-035636`, `cik=320193` (Apple). Microsoft filed
no Form 4 that day, and no other CIK appeared, confirming the issuer-CIK filter runs before
`drop_duplicates` as intended.

**Deviation from spec, discovered live:** `Form4.parse_xml` itself makes a network call per
reporting owner (`edgar.entity.Entity(cik).data.is_company`, to decide whether to reverse the
name) -- unrelated to anything in `insider_fetch.py`, but it means parsing a fixture is not
network-free by default. `test_insider_fetch.py` monkeypatches
`edgar.ownership.owners.Entity` so the suite stays offline; production code is unaffected (it
already expects to hit the network once per filing).

`parse_filing` reads `obj.non_derivative_table`/`obj.derivative_table` directly rather than
`to_dataframe()`/`get_transaction_activities()`: the higher-level summary APIs join every
reporting owner's name into one string and use a filing-level "remaining shares" figure, neither
of which supports section K's per-owner, per-row `shares_after`/`acquired_disposed` columns for a
joint filing.

#### Milestone 17.3 — Derive (`insider_derive.py`)
Status: done b58bc78

Tasks
1. `ingest/insider_derive.py` (≤ 220 lines; **pure** — DataFrame in, DataFrame/dict out; imports
   only pandas/numpy/stdlib; no network, no Firestore):
   - `CODE_KINDS: dict[str, str]` — the section K table, and `kind()` falls back to `OTHER`.
   - `trades(transactions, cfg, holder_counts) -> pd.DataFrame`: adds every derived column in
     section K, in the order listed there.
   - `clusters(trades, cfg) -> pd.DataFrame`, `issuer_summary(trades, cfg) -> pd.DataFrame`,
     `vs_13f(trades, clusters, cfg) -> pd.DataFrame`, `people(trades) -> pd.DataFrame`,
     `recent(trades, n) -> pd.DataFrame`.
   - `derive_all(transactions, cfg, holder_counts) -> dict` with keys
     `transactions, trades, clusters, issuer_summary, vs_13f, people, recent`.
2. `ingest/fixtures/insider_small.csv` (~24 rows, columns = `TRANSACTION_COLUMNS`) covering: an
   open-market `P` above `min_open_market_value` → `HIGH`; a `P` below it → `MEDIUM`; an `S` with
   `aff10b5_one` true → planned, `LOW`; an `S` with it false and a large value → `MEDIUM`
   discretionary; an `S` with `aff10b5_one` null → **not** counted as discretionary; an `A` and an
   `F` on the same day for one owner → `AWARD`/`TAX`, neither in any buy or sell count; a `G` gift;
   an `M` exercise; three distinct owners buying one symbol inside `cluster_window_days` → one
   cluster row; two owners only → no cluster row; an owner whose first `P` predates the log →
   `first_buy_in_window is None`; a symbol with `holders13f >= 1` and a buy → one `vs_13f` row.
3. `ingest/test_insider_derive.py`: `test_every_kind_occurs`; `test_award_is_not_a_buy` and
   `test_withholding_is_not_a_sale` (assert the `A`/`F` rows contribute 0 to
   `issuer_summary.boughtShares` / `soldShares`); `test_planned_and_discretionary_sales_are_counted_apart`;
   `test_unstated_10b5_1_is_not_discretionary`; `test_priority_table`;
   `test_cluster_needs_min_insiders`; `test_first_buy_is_null_when_log_is_too_short`;
   `test_vs_13f_requires_a_tracked_holder`; `test_trades_does_not_mutate_input`.
4. `ruff format .`, `ruff check .`, `pytest`.

Acceptance criteria
- [x] `pytest ingest/test_insider_derive.py` green, ≥ 10 tests, no network.
- [x] `insider_derive.py` ≤ 220 lines, contains no `firestore`/`google`/`edgar` import.
- [x] Every code in the section K table appears as a key of `CODE_KINDS`.
- [x] `issuer_summary` computed over the fixture reports `boughtShares` counting only `code == "P"`
      rows, verified by an explicit assertion against a hand-computed number in the test.

**Deviation from spec, discovered while writing the fixture:** section K's own formula for
`is_discretionary_sale` (`code == "S" and aff10b5_one is not True`) would count an unstated
checkbox (`aff10b5_one is None`) as discretionary, since `None is not True` is `True` in Python
-- but section K's own prose two lines later, and the milestone's explicit fixture/test
(`test_unstated_10b5_1_is_not_discretionary`), both require the opposite: "not stated" must never
read as discretionary. Implemented as `aff10b5_one == False` (a strict equality that excludes
`None`), matching the milestone's own test over the ambiguous formula text.

#### Milestone 17.4 — Store and CLI (`insider_store.py`, `insider.py`)
Status: done 4a497b7

Tasks
1. `ingest/insider_store.py` (≤ 200 lines), mirroring `ownership_store.py`:
   `STATE_BLOB = "parquet/insider_transactions.parquet"`, `RAW_PREFIX = "raw_insider/"`,
   `TRADE_FIELDS`, `read_state`, `write_state`, `headline_counts`, `build_feed`,
   `build_issuer_docs(tables, cfg, only_symbols)`, `build_people_docs(tables, cfg, only_ciks)`,
   `write_firestore(db, feed, issuer_docs, people_docs)`. Copy two settled decisions from
   `ownership_store.py` rather than re-deriving them: headline counts are computed over **every**
   trade on file with the window measured from **today** (not from the newest filing), and the feed
   is written **after** the issuer/people docs so an interrupted run leaves no feed pointing at
   pages that were never written.
2. `ingest/insider.py` (≤ 200 lines), mirroring `ownership.py`: `--dry-run`, `--since`, `--until`,
   `--rebuild`; `GCS_BUCKET` required; `read_holder_counts(db)` → **error and exit 1 when `None`**;
   `_since()` from state minus `refetch_overlap_days`; skip accessions already in state; write only
   touched issuer/people docs unless `--rebuild`; `step_summary`. `--dry-run` must not write
   Firestore, must not write GCS state or raw XML.
3. `ingest/test_insider_store.py`: doc shapes match section K; `--rebuild` vs touched-only selection;
   a `headline_counts` test with an injected `now` proving a stalled pipeline reports zero for the
   window; and a test that `write_firestore` commits the feed last.
4. `ruff format .`, `ruff check .`, `pytest`.

Acceptance criteria
- [x] `pytest ingest/test_insider_store.py` green; no network, no real Firestore.
- [x] `python insider.py --dry-run --since <recent date>` prints a summary and writes nothing
      (verified by checking the GCS state blob's generation is unchanged).
- [x] With `meta/holder_counts` absent, `python insider.py --dry-run` exits 1 with a message naming
      the missing document — it does not fall back to a universe-wide fetch.
- [x] Every doc built from the fixture is < 1 MB.

**Manual network check (2026-09-09):** `python insider.py --dry-run --since 2026-09-01` against
real EDGAR, Firestore and GCS. First attempt crashed inside `derive_all` --
`ValueError: unconverted data remains when parsing with format "%Y-%m-%d": "-05:00"` -- a handful
of real filers' `transactionDate` values carry a trailing UTC offset that none of the three
hand-built fixtures happened to contain. Fixed in `insider_derive.trades()` by keeping only the
`YYYY-MM-DD` prefix before parsing (see the milestone's commit). Re-run succeeded: window
`2026-09-01 .. 2026-09-09`, universe **1,565 issuers** at `universe_min_holders: 1` (well above
the plan's "~600-symbol" estimate -- worth a closer look during 17.5's volume measurement, since
it directly drives daily filing volume and Firestore write count), 4,541 new transaction rows,
0 failed filings, every SEC code represented (`SELL 2045, EXERCISE 757, AWARD 660, TAX 449,
DISPOSITION_TO_ISSUER 211, OTHER 138, BUY 125, GIFT 104, CONVERSION 52`). Confirmed after the run:
`parquet/insider_transactions.parquet` does not exist in GCS and `raw_insider/` is empty --
`--dry-run` wrote nothing.

**The "`meta/holder_counts` absent" case was verified by code inspection and the unit suite, not
against real Firestore:** `insider.py` checks `read_holder_counts(db) is None` and exits 1 with a
message naming `meta/holder_counts` before ever calling `universe_ciks` (`insider.py` main());
`test_universe_ciks_raises_when_holder_counts_missing` (17.2) covers the same contract at the
function level. The real Firestore project already has `meta/holder_counts` published from prior
milestones' ingest runs, and deleting it there to exercise this path live would touch production
data the site currently serves from, for no benefit over the two checks above.

#### Milestone 17.5 — Workflow, backfill, measured volume
Status: done f5c3a9c

**Implementation note (deviation from spec):** task 2 says the backfill runs "via
`workflow_dispatch`"; it was run locally instead, in the same one-month windows, after checking
with the user given the scale this milestone discovered (below) — a full year across 1,565 issuers
writing real production data was worth a deliberate go-ahead rather than an autonomous
`workflow_dispatch` chain. Same code path either way: `insider.py --since <window-start> --until
<window-end>`, no `--dry-run`.

**Two real bugs found only by running for real** (fixtures alone would never have caught either):
1. A handful of real filers' `transactionDate` values carry a trailing UTC offset ("-05:00") on
   what is otherwise always a bare calendar date. Fixed in `insider_derive.trades()` (Milestone
   17.4's commit) by keeping only the `YYYY-MM-DD` prefix before parsing.
2. When a fetch window's `until` touches today, `edgartools` prints a Unicode warning ("For
   today's filings: get_current_filings()") that crashes on the legacy Windows console's cp1252
   encoding -- hit only by the real daily-cron code path (`insider.py` with no `--since`/`--until`,
   which defaults `until` to today), never by a `--since`/`--until` backfill window. Fixed with a
   `sys.stdout.reconfigure(errors="replace")` guarded to `sys.platform == "win32"`; a no-op on the
   Linux runner `insider.yml` actually runs on.

**Measured numbers:**
- Universe at `universe_min_holders: 1`: **1,565 issuer CIKs** (of 1,633 symbols in
  `meta/holder_counts`) -- well above the plan's "~600" estimate, because `universe_min_holders: 1`
  includes every symbol any of the 11 tracked managers has ever held, not just consensus names.
- Single-day Firestore write volume, measured directly (not estimated from a multi-day window,
  which double-counts symbols/owners touched more than once): **305-610 writes/day** across three
  sample days (2026-09-02, -04, -08). Comfortably under the 2,000/day gate -- **no cut to
  `max_trades_per_doc` or the universe was needed.**
- Full backfill, `2025-09-01` .. `2026-09-09`, 13 monthly windows: **242,029 transaction rows,
  79,157 distinct filings, 1,548 issuers, 20,765 people** on file at the end.
  `parquet/insider_transactions.parquet` exists in GCS (16.6 MB) and `read_state` loads it; 79,335
  objects under `raw_insider/`.
- Per-window write counts (one-time backfill cost, not the daily steady state):
  4,366 / 4,184 / 4,589 / 5,421 / 5,743 / 7,939 / 8,285 / 5,383 / 8,431 / 6,919 / 4,789 / 5,243 /
  2,014 documents for Sep 2025 through the final Sep 1-9 2026 window, respectively.
- Per-window wall-clock time ranged from ~15 minutes (quieter months) to ~110 minutes (Feb, Mar,
  May, Jun 2026) -- driven by `Form4.parse_xml`'s own per-reporting-owner network call (see
  Milestone 17.2's notes), not by anything in this pipeline's own code. `insider.yml`'s
  `timeout-minutes: 120` covers every month observed, with the busiest month close to it -- worth
  watching if a future busier month runs long via `workflow_dispatch`.
- Transient failures during the backfill: a few dozen filings per busier month hit "the read
  operation timed out"; two runs hit a transient SEC `503` on `ticker.txt` before any filing was
  fetched. Neither needed a code change -- `insider.py`'s already-in-state accession dedup meant
  simply re-running the same window only re-fetched what had failed (confirmed: re-running a window
  after a partial failure fetched exactly the missing accessions and nothing already on file).
- **One real daily-cron-style run** (`python insider.py`, no `--since`/`--until`, run after the
  full backfill): window auto-derived from state as `2026-09-05 .. 2026-09-09`; EDGAR's own index
  had data only through `2026-09-08` (today's filings are not yet indexed -- the built-in
  `refetch_overlap_days: 3` window is what lets a later day's run pick them up); 0 new transaction
  rows (everything already on file), 1 Firestore document written (the feed, refreshed). Green.

Tasks
1. `.github/workflows/insider.yml`, copied from `ownership.yml`: daily cron (offset from the
   ownership cron so the two never contend), `workflow_dispatch` with the same four inputs,
   `permissions: contents: read`, `concurrency: insider`, `pytest` before the run.
2. Backfill: run `insider.py --since <start_date> --until <today>` in windows of at most one month
   via `workflow_dispatch`, so a failure costs one window rather than the whole history.
3. Record in this milestone's notes the **measured** numbers: filings listed, filings fetched,
   transactions parsed, failures, Firestore documents written, and wall-clock time for one daily run
   and for one backfill window.

Acceptance criteria
- [x] `insider.yml` exists, its cron differs from `ownership.yml`'s, and `permissions` is
      `contents: read`.
- [x] One real daily run is green and its measured numbers are written into this file.
- [x] Measured daily Firestore writes are < 2,000 (against the 20K/day free tier shared with the
      other two pipelines); if not, `max_trades_per_doc` or the universe is cut before the cron is
      left enabled.
- [x] Backfill from `start_date` complete; `parquet/insider_transactions.parquet` exists in GCS and
      `read_state` loads it.

#### Milestone 17.6 — Web: types, reads, `/insiders`
Status: done d73fbb3

**Verification note:** no headless browser was available in this environment (Playwright's
binaries were not installed, and installing them was declined per the user's own instruction to
discard an unrelated pending Playwright dependency addition this session found). Verified instead:
`tsc -b` (strict mode) and `vite build` both clean, `npm run lint` clean of anything from these
files, `npm run test` green, the dev server serving `/insiders` with a 200, and a direct fetch of
`insider/feed` over the public Firestore REST API (the same read `fetchDoc` performs) confirming
the live, backfilled document's field shapes match `insiderTypes.ts` exactly. The URL-persisted
filter/search and the HIGH-priority/planned-vs-discretionary visual distinctions were verified by
code inspection against `/ownership`'s already browser-verified pattern (Milestone 4/16C), not by
an interactive reload in this session.

Tasks
1. `web/src/insiderTypes.ts` — `InsiderKind`, `InsiderTrade`, `InsiderCluster`, `InsiderFeed`,
   `InsiderIssuer`, `InsiderPerson`, mirroring section K exactly. Its own file so `types.ts` and
   `ownershipTypes.ts` both stay under 300 lines.
2. `web/src/data.ts` — `getInsiderFeed`, `getInsiderIssuer(symbol)`, `getInsiderPerson(cik)`.
   **These go through `fetchDoc`, not `fetchDatasetDoc`**: like the ownership docs they are rewritten
   in place by their own pipeline and are not part of a 13F dataset snapshot, so they must not be
   cached by the dataset cache.
3. `web/src/insider.ts` — `filterTrades(trades, filter, query)`, `kindLabel`, `roleLabel`,
   `KIND_COLORS` (`BUY` → `STATUS_COLORS.NEW`, `SELL` → `STATUS_COLORS.SOLD_OUT`,
   `AWARD`/`EXERCISE`/`TAX`/`GIFT`/`CONVERSION`/`OTHER` → the neutral `#6b6759`), `personHref`.
   Prices and values are plain dollars — reuse `format.money`, and **do not** reuse `format.pct`,
   whose 13F fraction convention does not apply here (the same trap `ownership.ts` documents).
4. `web/src/pages/InsiderPage.tsx` + `web/src/components/insider/TradesTable.tsx`,
   `KindBadge.tsx`, `ClusterTable.tsx`. Follow the current design exactly: shadcn `Tabs` for the
   filter row and `Input` for search as on `/ownership`, `StatTile` headline row with the window
   named in the label, `SortableTableHead` + `useSortableRows`, `ColorBadge` for kind, `Badge` for
   role, `Explain` above each table, `CsvExport` above each table, warm paper/ink palette, no new
   shadcn component.
5. Route `/insiders` in `App.tsx` and a `Header.tsx` nav link.
6. `web/src/insider.test.ts`: `filterTrades` per filter; `kindLabel` never returns "Bought" for `A`
   or `M` and never "Sold" for `F` or `G`.

Acceptance criteria
- [x] `/insiders` renders the feed with headline tiles whose labels state their window and scope.
- [x] Filter and search live in the URL (`?filter=`, `?q=`) and survive a reload, as `/ownership` does
      (same `useSearchParams` code path as `OwnershipPage`, not independently re-verified live).
- [x] An award, an exercise and a tax-withholding row are visibly distinct from a buy and a sale,
      and a planned sale is labelled apart from a discretionary one (`KindBadge` + the
      `saleBasisLabel` note, tested in `insider.test.ts`).
- [x] `npm run test`, `npm run build`, `npm run lint` green; `git diff web/package.json` empty.
- [x] `insiderTypes.ts` (136 lines) is under 300 lines. `types.ts` is 314 lines -- already over
      300 before this milestone touched it (unrelated prior work); this milestone added nothing to
      it and does not own bringing it back under the line, which would mean refactoring code this
      milestone didn't write.

#### Milestone 17.7 — Web: stock page section and person page
Status: done 53b7917

**Implementation note:** section K's `insider_issuers/{symbol}` doc shape carries no cluster
field, so the "cluster flag when present" task needed a source for it. Rather than add a field to
the Python-side doc (a backend change this milestone was not scoped to make), `InsiderActivity`
makes a second, independent `getInsiderFeed()` read alongside the issuer read and checks
`feed.clusters` for the symbol -- both reads are equally uncoupled from `StockPage`'s loading
gate, so this costs one extra small Firestore read per stock page view, not extra risk.
(Superseded 2026-09-25: the feed is ~900 KB, so the badge now reads the few-byte `insider/clusters`.)

**Verification note (same limitation as 17.6):** no headless browser or React Testing Library is
set up in this project, so "the 13F sections still render when the insider read fails" is a
structural guarantee, not an interactive test -- `InsiderActivity`'s async state is never read by
`StockPage`, so a rejection inside it cannot reach the rest of the page. Checked instead:
`insider_issuers/WAY` and `insider_people/0002150055` (both real, from the Milestone 17.5
backfill) fetched over the public Firestore REST API and matched `insiderTypes.ts` field-for-field;
`insider_issuers/ZZZZNOPE` and `insider_people/0009999999` both 404 the way `getDoc()`/`fetchDoc`
already turn into `null` (confirmed against the existing ownership equivalents' proven behavior,
not independently exercised in a browser here).

Tasks
1. `web/src/components/stock/InsiderActivity.tsx` — reads `insider_issuers/{symbol}`; **absent ⇒ the
   section is not rendered**, exactly like `MajorShareholders`. Shows the summary tiles, the cluster
   flag when present, and the recent trades table. A one-line note that these dates are the
   insider's own transaction dates, independent of the selected 13F quarter — the same clarification
   `MajorShareholders` already carries.
2. Wire it into `StockPage.tsx` below `MajorShareholders`, using its own `useAsyncData` so a missing
   insider doc never blocks the 13F sections.
3. `web/src/pages/InsiderPersonPage.tsx` at `/insider/:cik` — the person's roles, issuers and
   trades. Link to it from every trades table via `personHref`.
4. Cross-links both ways: the insider trades table's symbol column uses `StockLink` (so it carries
   `?period=`), and the stock page's insider section links to `/insiders?q=<symbol>`.

Acceptance criteria
- [x] A stock with insider data shows the section; a stock without one shows no empty shell and no
      error.
- [x] `/insider/:cik` renders for a person in the feed and shows an explicit empty state otherwise.
- [x] The 13F sections of the stock page still render when the insider read fails -- structural
      guarantee (see note above), not an interactive forced-rejection test.
- [x] `npm run build` and `npm run lint` green.

#### Milestone 17.8 — Docs and close-out
Status: done 1f0b4b1

Tasks
1. `docs/METHODOLOGY.md`: an "Insider transactions (Form 4)" section — the full code table, what a
   `BUY` is and is not, planned vs discretionary sales, the universe rule and that it moves with the
   13F quarter, `first_buy_in_window` being null-when-unknown, and the standing limitation that
   Form 4 covers only Section 16 insiders of the issuers we track.
2. `README.md`: one paragraph and the `/insiders` route.
3. `docs/ARCHITECTURE.md`: the third pipeline in both the system diagram and the data-flow section.
4. Tick every AC box above and set each `Status:` line to `done <short sha>` in a `docs:` commit.

Acceptance criteria
- [x] METHODOLOGY names every transaction code and states plainly that awards and exercises are not
      purchases and that withholding and gifts are not sales.
- [x] ARCHITECTURE shows three pipelines and the single `meta/holder_counts` join between them.
- [x] Every AC box in 17.1–17.8 is checked and every `Status:` line carries a sha.
- [x] Full suite green: `pytest` in `ingest/`, `npm run test`, `npm run build`, `npm run lint`
      (161 ingest tests, 77 web tests, both clean, both green at commit 1f0b4b1).

---

## Milestone 18 — Copy-trade aids  (built by the dev model, one sub-task per commit)

Status: done (18.1-18.5 below; docs commit follows)

Small additions that make the published rows easier to act on. No price feed: everything below is
formatting of rows the pipelines already publish, plus two new Python fields (L, `implied_price`).

18.1 — Copyability (table L, `meta/latest.copyability`, a scatter and table on `/managers`).
Status: done eea5fc8
- [x] `copyability()` is pure and tested: turnover, top-10 weight, held-after-4-quarters, nulls where the window cannot tell.
- [x] `/managers` shows turnover against concentration with the manager's short name, and a sortable table of the same rows.
- [x] The section says in one line that this is mechanical fit, not returns.

18.2 — Activity timeline on the stock page: Form 4 buys and sells at their own price, 13D/13G events as dated markers, on one time axis.
Status: done 02fc32f
- [x] Renders from docs the stock page already reads; absent insider or ownership docs shrink the chart, never hide the 13F sections.

18.3 — Sellers-appearing strip on the stock page: 13F trims/exits in the selected quarter, 13D/13G decreases/exits, and discretionary insider sales in the insider window, each its own light.
Status: done cd8a57d
- [x] Planned sales are never counted as discretionary. Missing source docs read as "no data", not "no sellers".

18.4 — Implied quarter-end price: `stock_trend.implied_price` drawn as a step line on the 18.2 timeline.
Status: done d833669
- [x] Median over holders; null with no holder; test covers a thousands-reporting outlier.

18.5 — Hedge badge: `manager_quarters.options{calls, puts}` and a PUT / CALL badge on the manager's positions table.
Status: done b8fd062
- [x] A position the manager also holds puts on is badged, with the standing "reported put exposure, not short" wording.

Verification: `pytest` 165 green, `npm run test` 82 green, `npm run build` and `npm run lint` clean
at b8fd062. Browser check against live Firestore at 1280 px: the stock page strip and timeline on
NVDA (sells only, no 13D/G doc) and GPI (buys plus three 13D filings, all three markers drawn and
labelled after the axis fix); `/managers` renders without the section. The copyability, `implied_price` and
`options` fields appear on the site only after the next full 13F ingest publishes them; until then
the section and the badges are hidden and the timeline draws without its 13F line.

## Refactor 2026-09-25 (code only, no document shape changed)

A review pass. Every Firestore and GCS shape above is unchanged; only where code lives moved.

- `pipeline.py` holds what the three CLIs had each copied: `.env` + EDGAR identity, Firestore and
  GCS setup, the run summary, and for ownership/insider the GCS log, the fetch-and-parse loop and
  the feed-last publish. `ownership.py`/`insider.py` no longer import from `ingest.py`, and the
  stores no longer import `store`'s private names. Milestone 8/17 specs above name the old
  per-module `read_state`/`write_state`/`write_firestore`/`to_filing`/`roster_ciks`; the
  behaviour they specify is what `pipeline.py` now does once.
- Issuer/investor/person docs are built with one sort and `groupby` instead of a full-table
  filter per key.
- One retrying HTTP session (429/5xx, POST included) for SEC and OpenFIGI replaces the one-shot
  OpenFIGI 429 retry. The securities write-back uses `commit_in_batches`.
- The Windows console fix (`sys.stdout.reconfigure`) moved from `insider.py` to `edgar_login`,
  so `ownership.py` and `ingest.py` no longer crash on edgartools' warning on a Windows console.
- `insider.py` reads sectors with one batched `get_all` instead of one read per symbol.
- `derive._mean_change` replaces two copies of the same "mean weight change" loop; it now skips
  an undefined change the way `subsetSignals.ts` always did (parity fixture unchanged).
- Web: legacy fallbacks removed (see "Legacy stock latest"); `FeedFilters` and `QuarterSelect`
  replace the copies on Ownership/Insiders and Stock/Manager/Patterns; the `BiggestAdds` and
  `BiggestTrims` wrappers are gone.

## Milestone 19 — security-master cutover

Status: done 59dfd06 (ec7e100 also carries the four file deletions; 59dfd06 is the first commit that runs)

Ticker, CIK, SIC and sector now come from [security-master](https://github.com/zhuy9/security-master),
the user's open dataset of US-listed stocks, ETFs and closed-end funds keyed by composite FIGI,
through its Python client. It replaces SEC's ticker lists (`company_tickers.json` and the frozen
`ticker.txt`), the per-CIK `submissions` calls, and `sectors.py`, which moved to security-master.

**New dependency:** `security-master`, installed from GitHub and pinned to a commit in
`ingest/requirements.txt`. Standard library only; it caches the dataset in memory and under
`~/.cache/security-master`, and refreshes it from GitHub at most hourly. Since its first PyPI
release it installs from PyPI instead, pinned to a version (`security-master==0.1.1`). The
version pins the client code only; the data keeps refreshing.

Decisions (confirmed by the user):
- Full cutover, no fallback to the SEC path. CUSIP -> composite FIGI stays on OpenFIGI: CUSIPs
  are licensed, so they never leave this repo's private `securities/` cache. FIGI -> everything
  else is security-master.
- Tickers are in SEC form: `BRK-B`, not `BRKB`. Share-class symbols, their `stocks/{symbol}` doc
  ids and their page URLs change on the next full ingest. No document shape changes.
- The `securities/` cache is history. security-master only knows securities listed since
  2026-10-19, so an entry is overwritten only when security-master knows that exact security. A
  holding acquired or delisted before then (Hess, Activision, Pioneer, ...) keeps its cached entry.
- Lookup order: composite FIGI. Ticker (edgartools hint, then OpenFIGI's) only when OpenFIGI has
  no FIGI, which is its gap for CINS CUSIPs (Chubb, ASML), since a dead security's ticker may
  belong to another company by now. A note or warrant takes its issuer's CIK and sector through
  the ticker part before the space or slash, and keeps its own symbol.
- `ETP` and `Closed-End Fund` are "ETF / Fund" (closed-end funds used to read Unknown).
- `ownership.py` (issuer CIK -> ticker hint) and `insider.py` (symbol -> CIK for the universe)
  use security-master's lists through `enrich.cik_to_ticker()` and `enrich.ticker_to_cik()`. A hint
  is ignored when OpenFIGI's own ticker marks a note, preferred or warrant ("WHLR 8.75 PERP D"), so
  an issuer-level hint never relabels one as the stock.
- The 13D/13G and Form 4 logs in GCS store each row's symbol from fetch time. `ownership.py
  --rebuild` re-keys the whole log from the (re-resolved) cache; `insider.py` re-stamps symbols
  from today's universe on every run, and an issuer with several held share classes is labelled
  with its most-held one (Lennar stays `LEN`). Without this, a changed ticker splits a stock's
  ownership and insider history from its page.
- Saved browser watchlist items under an old share-class symbol (`BRKB`) stop resolving; remove
  and re-add them.

Measured before the switch, over all 12 quarters (2,795 equity CUSIPs): 97.1% (2023-09-30) to
99.1% (2026-06-30) of holdings value resolves through security-master; the rest is history the
frozen cache keeps. A dry `--refresh all` over all 5,647 cached entries (the production ingest
re-resolves only the CUSIPs in its 12-quarter window; `ownership --rebuild` the 13D/13G ones)
rewrites 453: tickers to
SEC form and current names; about 10 share classes the old SEC path had collapsed onto one ticker
split apart (Wiley A/B, Rush A/B, Kelly A/B, Petrobras common/preferred ADRs); and sectors brought
up to the current SIC table, since cached sectors were never revisited.

- [x] `enrich.py` resolves through security-master. `sec_ticker_to_cik`, `sec_sic`, `api_constants.py`, `sectors.py`, `test_sectors.py` and `reconcile_sectors.py` are gone.
- [x] `ownership.py` and `insider.py` use `enrich.cik_to_ticker()` / `enrich.ticker_to_cik()`.
- [x] Tests fake security-master, and `conftest.py` fails any test that reaches its network. No real CUSIPs in `test_enrich.py`.
- [x] `pytest` green, `ruff check` clean. `ingest.py --dry-run --refresh all`, `ownership.py --dry-run` and `insider.py --dry-run` run end to end.
- [x] README, ARCHITECTURE, METHODOLOGY and CLAUDE.md describe the new path. The GICS agreement figure is gone from the README.
- [x] Rollout, in order: push; Ingest workflow with `refresh=all` (green, `meta/latest` switched); then Ownership and Insider workflows with `rebuild=true`. `/stock/BRK-B` shows Major Shareholders and `/stock/LEN` shows insider trades.

Verification: `pytest` 171 green and `ruff check` clean; `npm run test` 81 green, `npm run lint`
and `npm run build` clean. Dry runs against production (reads only): `ingest.py --refresh all`,
`ownership.py` and `insider.py`, each with and without `--rebuild`. Production rollout on
2026-10-19: Ingest `refresh=all` (run 39314824680) published dataset `cb11c7d0...`, with
`stocks/BRK-B` present and `stocks/BRKB` gone; Ownership `rebuild` (39316886026) wrote
`ownership_issuers/BRK-A` (4 events, Buffett's own 13D/As) and `BRK-B`, `LEN-B`, `BF-A`; Insider
`rebuild` (39316890594) kept `insider_issuers/LEN` (162 trades) and moved Alphabet, Super Micro and
EQR to `GOOGL`, `SMCI` and `VMRK`. Not done: the Form 4 history of issuers new to the insider
universe (Berkshire, for one) only starts with new filings; backfill with `since`/`until` slices
if wanted. The old-symbol docs (`ownership_issuers/BRKB`, `insider_issuers/GOOGN`, ...) stay in
Firestore as orphans nothing links to.

#### Milestone 19.1 — Insider predecessor CIKs

Status: done 9e8139c

Exxon Mobil Corp (CIK 0000034088) became ExxonMobil Holdings Corp (CIK 0002115436) in a 2026
holding-company reorganization; the new company took `XOM`, and the old one filed its 25-NSE on
2026-07-02. SEC's ticker lists, and so security-master, map `XOM` to the new CIK only, which has no
Form 4s yet, while 42 Form 4s since 2025-09-01 sit under the old one. Neither the old SEC path nor
the cutover ever fetched them. `signals_config.json` → `insider.predecessor_ciks` maps a current
CIK to its predecessors, and `universe_ciks` adds those under the same symbol.

A scan of the 109 issuers new to the universe after Milestone 19 for successor filings (8-K12B,
8-K12G3) found Exxon plus five foreign private issuers (Alamos, Baytex, B2Gold, Ferrari, Nutrien),
which file no Form 4s, so Exxon is the only entry.

- [x] `universe_ciks` adds predecessor CIKs under the current symbol; tested.
- [x] One `insider` backfill from `start_date` fetches Exxon's history; `/stock/XOM` shows insider trades.

Verification: `pytest` 172 green, `ruff check` clean. Insider backfill `2025-09-01 .. 2026-10-19`
(run 39327472075): universe 1,552 issuers (one more: the predecessor CIK), 51 new transaction rows,
0 failed filings; `insider_issuers/XOM` holds 51 trades by 23 insiders.

## Milestone 20 — Quarterly issue (`/quarterly`)  (planned by the planning model; built by the dev model)

Status: done f7978ff, except the optional 20.5 live check, which waits on the user's ANTHROPIC_API_KEY. The user confirmed every default below on 2026-11-18. Pushed, rules deployed and first issue published 2026-11-18; insider pages refreshed 2026-11-19.

One page per 13F quarter, in a new tab, that says in short tables and plain sentences what
changed: what the tracked managers bought and sold, where they split, who filed a 13D/13G, and what
insiders did. Contract: **section M**, the two `quarterly/*` rows in the Firestore table, and the
`quarterly` block in `signals_config.json`. Sub-milestones 20.0 → 20.6 are sequential; 20.5 is
optional. Do not start the next until every AC box of the current one is checked.

**Decisions — the user confirmed each default on 2026-11-18:**
1. Tab label "Quarterly", route `/quarterly`. The header goes to six links.
2. Storage: a new top-level collection `quarterly/` (the user runs one rules deploy). Or
   `meta/quarterly_index` + `meta/quarterly_{period}`: no deploy, but it crowds `meta/`.
3. Event sections report two windows: filed during the quarter, and filed since it ended. Or the
   quarter only.
4. The 13F lists count **net** buyers and sellers (`bought`, `sold`, `split`). They are not the
   Patterns page's consensus tables, and Patterns does not change. The two differ on purpose:
   Patterns lists AMZN as both a consensus buy and a consensus exit at 2026 Q3; the issue lists it
   once, under "Where they disagree" (10 buying, 11 selling).
5. AI notes (20.5): the Anthropic Messages API, model `claude-fable-5-1`, secret
   `ANTHROPIC_API_KEY`. That is a paid API account, separate from a Claude subscription; about one
   small call per monthly run. Or skip 20.5: the issue is complete with template text only.
6. Back issues: only the current issue at launch. `quarterly.py --period` builds an older one by hand.
7. Font: Geist only. A serif headline face would be a new dependency.
8. Insider buyer counts (found 2026-11-18, affects section K, not only this milestone): a joint
   Form 4 lists several reporting owners (a fund, its GP, its adviser, the people behind them),
   and each becomes its own row and its own "insider". 18 of the 63 published clusters are one
   filing group counted 3–9 times (KOD and MDGL are Baker Bros' six entities; the other 16 were
   there before the roster change), and KOD's issuer doc fills its 500-trade cap with six copies
   of each trade; its bought value is six times too high. Default: fix section K first (Milestone
   20.0); `insider_buys`, `isCluster` and the `cross` `INSIDER` set then inherit it.

**Decisions (locked by the user, 2026-11-17):** a page on the site, in a new tab; template text is
the base; an LLM may be blended in, because it runs rarely; not only 13F — 13D/13G and Form 4 too.

**Decisions (locked by this plan):**
- Python computes every number and writes every template sentence. The browser renders. Same rule
  as "Where logic lives".
- No new signal math. Every number is a count or a sum over rows that sections A–K already define.
- No SEC request. The issue reads only what the three pipelines already stored.
- No new Python or npm dependency. 20.5 uses `requests`, already installed for OpenFIGI.
- No new workflow. The issue is built in the last step of the monthly ingest job. Each monthly run
  rebuilds the current issue, so its `since` window grows. When a newer quarter becomes the issue
  period, the old issue is no longer rebuilt.
- Written in place (`quarterly/{period}`, `quarterly/index`), not under `datasets/`: an issue is
  built after the snapshot switch, and old issues must outlive `prune_datasets`.

**Verified facts — do not re-derive, do not deviate without asking** (checked live, read-only,
against the production archive on 2026-11-17):
- GCS has `parquet/<table>/<period>.parquet` for every period in `meta/latest.periods`. It also
  has `2023-09-30`, which left the 12-quarter window and is no longer rewritten (last updated
  2026-10-19). Read only periods listed in `meta/latest.periods`.
- The archive is written 5–6 minutes before `meta/latest.updatedAt`, in the same run
  (2026-11-17: Parquet 03:08:35–03:08:46 UTC, `updatedAt` 03:14:17 UTC). firebase-admin returns
  `updatedAt` as a timezone-aware datetime, and `blob.updated` is timezone-aware too, so they
  subtract directly. `bucket.get_blob(name)` returns `None` for a missing object and fills
  `updated`; `bucket.blob(name)` does neither.
- `stock_quarter_summary` (C) columns: `period, symbol, name, manager_count, managers_total,
  pct_holding, avg_weight, median_weight, max_weight, total_value, new_count, added_count,
  trimmed_count, unchanged_count, sold_out_count, holders, sold_out, avg_change, raw, score,
  score_peak`. `holders` cells are numpy arrays of `{cik, short, value, shares, weight,
  prev_weight, change, status}`; `sold_out` cells are numpy arrays of `{cik, short, prev_weight}`.
  Iterate them; never test one with `if cell:` (an array's truth value raises).
- `biggest_new`: `period, cik, short, symbol, name, weight, value`. `high_conviction`: `period,
  symbol, name, managers, avg_weight, max_weight, new, added, manager_names`. `sector_rotation`:
  `period, sector, avg_weight, avg_prev_weight, avg_change, increasing, decreasing`.
- 13F weights and `avg_change` are fractions (`0.032` = 3.2%). 13D `pct` and `change_pp` are
  already percent and percentage points.
- At 2026-09-30, with `consensus_min_managers` 3: C has 1,942 rows, 1,727 with
  `manager_count > 0`, 3 symbols starting with `_`. `bought` 55 rows (META 13 buyers / 7 sellers,
  INTC 6/1, MOD 5/0, SKHY 5/0), 2 contested; `sold` 79 (GOOGL 3/16, GOOG 2/9, SNOW 0/6, MSFT 4/9),
  4 contested; `split` 24 (AMZN 10/11, TSM 9/7, NVDA 8/6, SPCX 6/7, UBER 5/5). Totals: opened 590,
  closed 620, added 949, trimmed 869, unchanged 499. Conviction: entered AVGO, CRM, INTC, KKR,
  SPGI; left AMAT, EA, LRCX, MU, WBD; 15 stayed. Coverage 40 of 40. These are the 20.3 dry-run
  check (they move if the archive is rebuilt).
- `meta/latest.coverage` is a list of `{period, filed[short], missing[short]}`.
- `ownership_derive.events()` rows carry `filed_at` (ISO date text, so text comparison is date
  order — `ownership_store` relies on this), `form` (`13D`/`13G`), `event`, `priority`,
  `investor_cik`, `investor_name`, `short`, `is_roster`, `is_activist`, `symbol`, `issuer_name`,
  `pct`, `change_pp`, `holders13f`, `accession`, `url`, `purpose`. `insider_derive.trades()` rows
  carry `filed_at`, `code`, `kind`, `owner_cik`, `symbol`, `issuer_name`, `value`, `is_planned`,
  `is_discretionary_sale`, `holders13f`; it turns placeholder symbols into `_ISSUER<cik>`, so the
  `_` rule drops them. `is_discretionary_sale` is false when `aff10b5_one` is None: such a sale
  counts as neither planned nor discretionary.
- `pipeline.publish(db, {"quarterly": {P: issue}}, "quarterly/index", index)` writes the pages,
  then the index last. Two writes per run.
- Web: `quarterLabel("2026-09-30")` in `format.ts` is `"2026 Q3"`; Python's `label` must match.
  `QuarterSelect({periods, value, onChange})` labels with `quarterLabel`. `fetchDoc<T>(path)` in
  `data.ts` returns `null` for a missing doc. `ManagerLink` needs `cik` and `label`; `StockLink`
  needs `symbol`. The footer already says "Not investment advice."
- `firestore.rules` allows reads only on a fixed list of collections. A new top-level collection
  is denied until it is listed and deployed.

Naming: Python `quarterly.py`, `quarterly_derive.py`, `quarterly_text.py`, `quarterly_llm.py`
(20.5); tests `test_quarterly_derive.py`, `test_quarterly_text.py`, `test_quarterly.py`,
`test_quarterly_llm.py`; Firestore `quarterly/{period}`, `quarterly/index`; web
`quarterlyTypes.ts`, `quarterly.ts`, `quarterly.test.ts`, `pages/QuarterlyPage.tsx`,
`pages/quarterly/*.tsx`; config block `quarterly`; workflow step "Build quarterly issue" in
`ingest.yml`.

#### Milestone 20.0 — Joint Form 4 filers count once
Status: done f0b8ae0; production refresh finished 2026-11-19: all 1,821 `insider_issuers` docs match a fresh build, and KOD went from 6 buyers and 500 rows (98 distinct) to 1 buyer and 130 rows (its one repeat is two identical grant lines the filing itself lists).

Tasks
1. Section K: `filer_group` and `is_primary`; clusters count `filer_group` (already in this file).
2. `insider_derive.trades()` adds both columns. `clusters`, `issuer_summary` and `vs_13f` count
   distinct `filer_group` and run on `is_primary` rows; `recent` keeps `is_primary` rows; `people`
   keeps every row.
3. `insider_store`: issuer docs and the feed list and count `is_primary` rows; person docs keep
   every row. No document shape changes (a cluster's `buyers[]` now holds group CIKs).
4. Tests: three owners on one filing are one buyer and one copy of the value; two owners who never
   file together are two; a group links through a shared owner across two filings.
5. After the push, refresh production from the log with no SEC request: every `insider_issuers`
   doc, `insider/clusters` and `insider/feed`.

Acceptance criteria
- [x] `pytest` green, `ruff` clean.
- [x] On the production log, the 18 joint-filer clusters of 2026-11-18 are gone, none is added,
      and each of the five largest filer groups is one sponsor's entities or a consortium that
      filed together (2026-11-18: Blackstone 56, Advent with ADIA 34, Insight 34, a family
      office 29, Carlyle 26). The step stays well under a second on the full log.
- [x] `insider_issuers/KOD` lists each transaction once.

#### Milestone 20.1 — Contract, config, rules
Status: done e2930ba; rules deployed 2026-11-18.

Tasks
1. Section M, the Decisions row, the architecture branch, the repo-layout entries, the two
   `quarterly/*` Firestore rows, the `ANTHROPIC_API_KEY` secrets row and Manual setup 9–10 are
   already in this file. Read them; change nothing without asking.
2. `ingest/signals_config.json`: a `"quarterly"` block with exactly the 5 keys at the end of
   section M, with those defaults. Do not bump `methodology_version`: no published signal changes.
3. `firestore.rules`: add `'quarterly'` to the allow-list. Update the copy of the rules in this
   file to match.
4. `CLAUDE.md`:
   - "Where logic lives": quarterly facts in `ingest/quarterly_derive.py`; its sentences in
     `ingest/quarterly_text.py`.
   - Commands: `python quarterly.py --dry-run`.
   - A "Quarterly issue gotchas" section, one line each: no new signal math (change section M
     first); event sections key on `filed_at`; a window before a pipeline's `start_date` is
     `noData`, shown as "no data", never 0; `holders13f` comes from C at the issue period, not
     `meta/holder_counts`; a missing or stale table means exit 1 and write nothing; never put a
     13D `purpose` or a Form 4 footnote in the issue or a prompt; no puts in the issue, never the
     word "short"; planned and discretionary sales are never summed; AI text is untrusted model
     output, checked field by field, rendered as plain text.
5. Commit `docs: plan milestone 20 — quarterly issue`.
6. Stop and ask the user to run `npx firebase-tools deploy --only firestore:rules`. The dev agent
   never deploys.

Acceptance criteria
- [x] This file contains "### M. Quarterly issue", two `quarterly/*` rows in the Firestore table,
      and Milestones 20.1–20.6.
- [x] `python -c "import json; print(sorted(json.load(open('ingest/signals_config.json'))['quarterly']))"`
      prints the 5 keys.
- [x] `firestore.rules` and the copy in this file both list `'quarterly'`; no other rules change.
- [x] After the user's deploy, an unauthenticated REST read of
      `quarterly/index` returns `NOT_FOUND`, not `PERMISSION_DENIED`:
      `curl.exe -s "https://firestore.googleapis.com/v1/projects/$env:FIREBASE_PROJECT_ID/databases/(default)/documents/quarterly/index"`.
- [x] `CLAUDE.md` has "Quarterly issue gotchas" naming `filed_at`, `noData`, `purpose` and the
      stale-table guard.
- [x] `pytest` and `npm run test` still green.

#### Milestone 20.2 — Facts (`quarterly_derive.py`)
Status: done 51e8da2

Tasks
1. `ingest/quarterly_derive.py`: typed, pure (frames and dicts in, dicts out; no network, no file,
   no Firestore). Public functions, the ones the tests call:
   - `label(period: str) -> str` → `"2026 Q3"`.
   - `issue_period(periods: list[str], coverage: list[dict], total: int, min_coverage: float) -> Optional[tuple[str, str]]`
     → `(P, prev)` per section M, or `None`.
   - `windows(period: str, prev_period: str, today: str) -> dict` per section M.
   - `stale_tables(updated: dict[str, Optional[datetime]], published_at: datetime) -> list[str]`
     → the table names that are missing (`None`) or older than `published_at − STALE_HOURS`
     (`STALE_HOURS = 6`, a code constant).
   - `facts(tables: dict[str, pd.DataFrame], events: pd.DataFrame, trades: pd.DataFrame, meta: dict, period: str, prev: str, today: str, cfg: dict) -> dict`
     → the issue doc of section M without the text fields (`headline`, `lede`, each section's
     `title` and `summary`) and with `ai` = `None`. `tables` keys: `stock_quarter_summary`,
     `biggest_new`, `high_conviction`, `high_conviction_prev`, `sector_rotation`. `cfg` is the
     whole config. camelCase keys; JSON-safe values (no NaN, no numpy types — reuse
     `store.records`). `builtAt` is set by the CLI, not here.
2. `ingest/test_quarterly_derive.py`, hand-made frames, made-up tickers only:
   - `windows("2026-09-30", "2026-06-30", "2026-11-17")` → quarter 2026-07-01..2026-09-30, since
     2026-10-01..2026-11-17; with today `2027-02-16` the since end is 2026-12-31.
   - `issue_period`: a newest period with 30 of 40 filed is skipped for an older one with 40 of
     40; the oldest period is never picked; nothing qualifies → `None`.
   - `stale_tables`: missing → listed; 7 h older → listed; 5 min older → not listed.
   - `label`: 2026-09-30 → "2026 Q3"; 2026-12-31 → "2026 Q4".
   - 13F lists, min 3 (buyers/sellers): 5/5 → `split` only; 5/1 → `bought`, not contested;
     5/3 → `split` (net 2 < 3); 7/3 → `bought`, contested; 2/0 → in no list; 1/5 → `sold`.
     `bought` order: net desc, then buyers desc, then symbol.
   - `rows_per_section` 1 caps `rows` while `total` counts every row that passed.
   - A symbol starting with `_` in C, in the events and in the trades appears in no section.
   - `conviction`: ENTERED, STAYED and LEFT rows, in that order; a LEFT row carries `prev`'s values.
   - `stakes`: a roster `UPDATED` event is dropped; a non-roster `HIGH` event with `holders13f` 0
     is dropped and one with 2 is kept; `event` None is dropped; an event filed on a window's
     first or last day is kept (inclusive); no row has a `purpose` key.
   - `noData`: with `insider.start_date` after the quarter window's start, `insider_buys` and
     `insider_sales` list `"quarter"` in `noData` and have no quarter rows.
   - `insider_sales`: one planned sale and one discretionary sale on a symbol → 1 and 1, values
     apart; a symbol with only planned sales is dropped; a sale with `aff10b5_one` None counts in
     neither.
   - `insider_buys`: the same owner twice counts once; `isCluster` at exactly
     `insider.cluster_min_insiders` buyers.
   - `cross`: a `bought` symbol with a HIGH 13D `NEW` → `["13F", "13D"]`; a symbol with insider
     buys only is not in `cross`; a `bought` row past the cap still counts.
   - `totals` sums; `json.dumps(facts(...), allow_nan=False)` succeeds.
3. Commit `feat: quarterly issue facts`.

Acceptance criteria
- [x] `pytest` green, `ruff format --check .` and `ruff check .` clean.
- [x] `quarterly_derive.py` does no I/O and stays under 300 lines.
- [x] Every case in task 2 has a test.

#### Milestone 20.3 — Text, CLI, workflow step, first issue
Status: done 51e8da2 (text), 5aa9985 (CLI), b91b174 (workflow step); first issue published 2026-11-18.

Tasks
1. `ingest/quarterly_text.py`, pure: `add_text(issue: dict, cfg: dict) -> dict` returns a new
   dict with `headline`, `lede`, and each section's `title` and `summary`.
   - Helpers: `pct1(0.0321)` → `"3.2%"`; `pp1(0.008)` → `"+0.8 pts"`;
     `names(["A", "B", "C", "D"])` → `"A, B, C and 1 more"`, `names(["A", "B"])` → `"A and B"`,
     `names(rows, total=16)` counts rows past the cap; `window_counts(section)` →
     `"12 during the quarter, 5 since it ended"` from `windowTotals`, with `"no data"` in place
     of a number for a window in `noData`. (No dollar helper: no sentence uses a dollar figure.)
   - Titles: `bought` "Most net buyers", `sold` "Most net sellers", `split` "Where they disagree",
     `new_positions` "Biggest new positions", `conviction` "High-conviction list", `sectors`
     "Sector shifts", `stakes` "Large-holder filings (13D/13G)", `insider_buys` "Insider buying",
     `insider_sales` "Insider sales (discretionary)", `cross` "Across filings".
   - Headline: `Managers bought {B1}, {B2} and {B3}; sold {S1}, {S2} and {S3}` (top 3 symbols of
     `bought` and `sold`). One side empty: `Managers bought {…}` or `Managers sold {…}`. Both
     empty: `A quiet quarter: no stock had {min} or more managers buying or selling on net`.
   - Lede: `{filed} of {total} tracked managers have filed for {label}. Together they opened
     {opened} positions, closed {closed}, added to {added} and trimmed {trimmed}.` Then
     ` Not yet filed: {names(missing)}.` when any are missing.
   - Section summaries (`n` = `total`, `X1` = the first row; the second sentence after "None:" is
     the empty case):
     - `bought`: `{n} stocks had more managers buying than selling. {X1} led: {buyers} bought or
       added, {sellers} trimmed or sold.` None: `No stock had {min} or more managers buying on net.`
     - `sold`: `{n} stocks had more managers selling than buying. {X1} led: {sellers} trimmed or
       sold, {buyers} bought or added.` None: `No stock had {min} or more managers selling on net.`
     - `split`: `Managers were close to evenly split on {n} stocks. The largest: {X1}, {buyers}
       buying and {sellers} selling.` None: `No stock split the managers.`
     - `new_positions`: `The largest new position: {short} opened {symbol} at {pct1(weight)} of
       its portfolio.` None: `No manager opened a new position.`
     - `conviction`: `{k} stocks are held at {pct1(min_weight)} or more of the portfolio by at
       least {min_managers} managers.` (`k` = ENTERED + STAYED rows) then ` Joined: {names}.` and
       ` Left: {names}.` when not empty. None: `No stock met the high-conviction bar.`
     - `sectors`: `{top} gained the most average weight ({pp1}).` when the first row's
       `avgChange` > 0, then ` {bottom} lost the most ({pp1}).` when the last row's < 0. Neither:
       `No sector moved.`
     - `stakes`: `Notable 13D/13G filings: {window_counts}.`
     - `insider_buys`: `Companies with open-market insider buying: {window_counts}.` (The cluster
       count is left to the page's badge: rows are capped, so a count from them would be short.)
     - `insider_sales`: `Companies with discretionary insider sales: {window_counts}. Planned
       (Rule 10b5-1) sales are counted apart.`
     - `cross`: `{n} stocks showed up in more than one kind of filing: {names}.` None: `No stock
       showed up in more than one kind of filing.`
   - Language rules: no advice words; never the word "short"; planned and discretionary sales
     named apart; a `noData` window reads "no data", never 0.
2. `ingest/test_quarterly_text.py`: each helper; the three headline cases; the lede with and
   without missing managers; each section's empty sentence; a `noData` window reads "no data";
   no output for the test issues contains `\bshort\b`.
3. `ingest/quarterly.py`:
   - Flags: `--dry-run` (print, write nothing), `--period YYYY-MM-DD` (build that issue; must be in
     `meta/latest.periods` and not the oldest).
   - Flow: `load_dotenv(HERE / ".env")`, `load_config`, `init_firestore`,
     `gcs_bucket("quarterly")`; `read_published` → meta; `issue_period` (or `--period`); read the
     five tables with `get_blob` and run `stale_tables` against `meta["updatedAt"]` — on any hit,
     print the names and exit 1 before anything else; `read_state` the ownership and insider logs;
     `holders` from C; `ownership_derive.events(log, load_funds(), cfg["ownership"], holders)`;
     `insider_derive.trades(log, cfg["insider"], holders)`; `facts`; `add_text`; set `builtAt`.
   - Dry run: print label, `P`/`prev`, windows, coverage, totals, headline, lede, and per section
     the id, `total`, `noData`, the first 3 symbols and the summary; then
     `len(json.dumps(issue))` bytes. No write.
   - Real run: read `quarterly/index` (missing → empty), `merge_index(index, issue) -> dict`
     (replace the entry for `P` or add it; newest period first; `updatedAt`), then
     `publish(db, {"quarterly": {P: issue}}, "quarterly/index", index)`.
   - `step_summary("Quarterly issue", [...])` with the label, the headline and per-section totals.
   - Exit 1 when no period qualifies or a table is stale; 0 otherwise.
4. `ingest/test_quarterly.py`: `merge_index` replaces the same period, adds a new one, keeps
   newest first.
5. `.github/workflows/ingest.yml`, after "Commit keepalive marker":
   ```yaml
   - name: Build quarterly issue
     if: ${{ github.event.inputs.dry_run != 'true' }}
     env:
       GOOGLE_APPLICATION_CREDENTIALS: ${{ runner.temp }}/sa.json
       GCS_BUCKET: ${{ vars.GCS_BUCKET }}
     run: python ingest/quarterly.py
   ```
   No other workflow change; `permissions` unchanged. (An `if:` without a status function keeps
   the implicit `success()`, so a failed ingest skips this step.)
6. First issue, after the 20.1 rules deploy: `python quarterly.py --dry-run`, compare it to the
   verified facts, then `python quarterly.py`.
7. Commits: `feat: quarterly issue text and builder`, `ci: build the quarterly issue after each ingest`.

Acceptance criteria
- [x] `pytest` green, `ruff format --check .` and `ruff check .` clean.
- [x] `python quarterly.py --dry-run` prints label `2026 Q3`, coverage 40 of 40, and the verified
      counts (or each difference explained); `quarterly/index` is still `NOT_FOUND` afterwards.
- [x] The dry-run doc size is under 100 KB.
- [x] `python quarterly.py` writes `quarterly/2026-09-30` and `quarterly/index`; the
      unauthenticated REST read now returns the index.
- [x] `ingest.yml` has the step; no secret is printed; `permissions` unchanged.

Verification (2026-11-18, dry run against production, reads only): `2026 Q3`, 40 of 40 filed; `bought` 55, `sold` 79, `split` 24; totals opened 594, closed 620, added 949, trimmed 869, unchanged 499 (the verified facts say 590 opened because that check left out 4 positions without a ticker; totals count every position); conviction entered AVGO, CRM, INTC, KKR, SPGI and left AMAT, EA, LRCX, MU, WBD; 44.7 KB. After the rules deploy (2026-11-18), the unauthenticated read returned `NOT_FOUND`, so the dry run wrote nothing; after `python quarterly.py --no-ai` it returned the index (`2026 Q3`, 10 sections, `ai` null).

#### Milestone 20.4 — Web: `/quarterly`
Status: done 0579447; live-data and 375 px checks passed 2026-11-18.

Tasks
1. `web/src/quarterlyTypes.ts`: the index and issue types from section M; section rows as a
   union keyed on `id`. No `any`.
2. `data.ts`: `getQuarterlyIndex()` → `fetchDoc('quarterly/index')`;
   `getQuarterlyIssue(period)` → `fetchDoc('quarterly/' + period)`.
3. `web/src/quarterly.ts`, pure, with `quarterly.test.ts`:
   - `issueText(issue)` → `{headline, lede, isAi}`: each field from `ai` when present, else the
     template; `isAi` true when either came from `ai`.
   - `windowLabel(window)` → `"Filed Jul 1 – Sep 30, 2026"`.
4. `web/src/pages/QuarterlyPage.tsx` plus `web/src/pages/quarterly/*.tsx` (one small component
   per section shape; each file under ~300 lines). Routes `/quarterly` (newest issue in the
   index) and `/quarterly/:period`. `NAV_LINKS` gains `{ to: '/quarterly', label: 'Quarterly' }`;
   the `/` redirect stays `/patterns`.
5. Look: an editorial page with the existing paper/ink tokens and Geist only. A masthead (kicker
   "Quarterly", the large label, a dateline with `builtAt` and coverage, and the issue picker
   using `QuarterSelect` over the index periods); headline and lede; `StatTile`s for opened,
   closed, added, trimmed; numbered section kickers (`01` …) with rules between sections;
   `bought`/`sold` and `insider_buys`/`insider_sales` side by side at ≥ 1024 px; tabular numbers.
   Reuse `StockLink`, `ManagerLink`, `ColorBadge`, `StatTile`, `Explain`, `AsyncStates`,
   `useAsyncData` and `format.ts`; shadcn `table` for rows.
6. Each section shows its template `summary`. An AI note, when present, shows under it. When
   `isAi`, one line under the lede: "AI-written summary · checked against the numbers below · not
   investment advice". Every text field renders as plain text; never `dangerouslySetInnerHTML`.
7. `noData` windows render "No data for this window", never an empty table or 0. Contested rows
   carry a small badge ("contested"). Stakes rows link the roster `short` to `/manager/:cik`;
   outside filers show `investorName` as plain text; insider rows link only the symbol (no person
   names in the issue).
8. Empty states: no index → "No issue yet"; an unknown period → "No issue for this quarter" with a
   link to the newest one.
9. Commit `feat(web): quarterly issue page`.

Acceptance criteria
- [x] `npm run test`, `npm run lint` and `npm run build` green.
- [x] `quarterly.test.ts` covers `issueText` (AI field wins; template fallback per field),
      and `windowLabel`; a render test covers every section kind, a no-data window, and an AI
      note with markup rendered as text.
- [x] `/quarterly` and `/quarterly/2026-09-30` render the issue in two reads; an unknown period
      and a missing index show their empty states.
- [x] At 375 px: no page-level horizontal scroll, and the six-link header wraps cleanly.
- [x] No `dangerouslySetInnerHTML`, no new npm dependency (`git diff web/package.json` is empty),
      no shadcn component beyond the 7.

Verification (2026-11-18, live site, headless Edge through the DevTools protocol with 375 px mobile emulation; plain `--window-size` cannot go below about 492 px): both URLs read `quarterly/index` and `quarterly/2026-09-30` (plus the site banner's `meta/latest`); `/quarterly/2020-03-31` shows "No issue for this quarter."; with the index read answered as missing, "No issue yet."; `scrollWidth` equals the 375 px viewport, and wide tables scroll inside their own box.

#### Milestone 20.5 — AI notes (`quarterly_llm.py`), optional
Status: code done 5aa9985; the first real call waits on the user's ANTHROPIC_API_KEY. The original forced tool request is incompatible with Fable 5.1. The revised contract below requires structured output.

Tasks
1. Before writing code, check the request shape below against the current Anthropic API docs.
   If anything differs, stop and ask.
2. `ingest/quarterly_llm.py`:
   - `facts_text(issue) -> str`: label, template headline, lede, and per section the title, the
     template summary and compact row lines with only symbols, roster `short`s, sector names,
     counts and percents. A non-roster filer is "an outside filer". Never a 13D `purpose`, a
     Form 4 footnote, a person's name, an issuer name or an outside investor's name. The same
     text is the prompt, the hash input and the validator's reference.
   - `factsHash` = sha256 of `facts_text` + model id + `PROMPT_VERSION` (a code constant). An
     unchanged hash reuses the stored `ai` with no call.
   - The call: `POST https://api.anthropic.com/v1/messages` (a code constant); headers
     `x-api-key`, `anthropic-version: 2023-06-01`, `content-type: application/json`; body
     `model` and `max_tokens` from config, a `system` prompt constant, one user message with
     `facts_text` and [structured JSON output](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
     via `output_config.format`. Use the model's default thinking behavior. Fable 5.1 rejects forced
     tool selection. Require headline and lede strings and a notes object whose optional string
     keys are limited to current section IDs. Close both objects to additional properties.
     Use `enrich._HTTP` with a 60 s timeout. Require `end_turn` and one JSON text block.
     Ignore thinking blocks. Fall back to templates on refusal, truncation or malformed responses.
   - `quarterly_llm.SYSTEM` defines the wording. Select neutral plain-text statements from
     the supplied facts, respecting section boundaries and the validator's character limits.
     Exclude new facts, causes, motives, opinions, predictions, advice and the banned word.
     Bump `PROMPT_VERSION` when the prompt, response contract or validation behavior changes.
   - The key: `os.environ.get("ANTHROPIC_API_KEY")`. Never printed, never in a URL. On a failed
     call print only the HTTP status and the API error type.
   - Validator, field by field, fail-closed (a failing field is dropped, never repaired):
     plain text only (no `<`, `>`, URL, backtick or markdown link); length caps (headline ≤ 90,
     lede ≤ 400, note ≤ 240 chars; code constants). Check whole
     statements against the issue for headline/lede and only the corresponding section for a note.
     Accept source sentences, compact row lines and supported paraphrases of coverage and manager
     counts. Keep signs, units, symbols, buyer/seller roles, windows and missing-data wording bound
     to the same fact. Ignore terminal sentence punctuation and thousands separators in comparisons.
     Every caps token (`\b[A-Z][A-Z0-9.\-]{1,6}\b`) must be an issue symbol, an
     all-caps roster short, or in the allow-list `SEC, ETF, CEO, CFO, US, AI, Q1, Q2, Q3, Q4`;
     no banned phrase (`should`, `recommend`, `advice`, `advise`, `price target`, `guarantee`,
     `will rise`, `will fall`, `undervalued`, `overvalued`, `bullish`, `bearish`, `\bshort\b`,
     `because`, `due to`); note keys must be section ids.
   - Result: `ai = {model, generatedAt, factsHash, headline|None, lede|None, notes}`, or `None`
     when the key is missing, the call fails or every field fails.
3. `quarterly.py`: call it after `add_text` on a real run only. `--dry-run` makes no API call.
   `--no-ai` publishes template-only and drops a stored `ai`. (No `--regenerate`: the model id
   and `PROMPT_VERSION` are in the hash, so changing either forces a new call.)
   A missing key or a failed call never fails the run (exit 0, template only).
4. `ingest.yml`: `ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}` on the "Build quarterly
   issue" step only. `ingest/.env.example`: `ANTHROPIC_API_KEY=`.
5. `ingest/test_quarterly_llm.py` with a fake `post` (no network): assert the closed schema
   and absence of forced tools. Test completed JSON, refusal, truncation and malformed responses.
   A valid answer passes; an
   invented number, an unknown ticker, markup, a URL, a banned phrase and an over-length field
   are each dropped alone; an HTTP error → `ai` None; an unchanged hash → no call; a missing key
   → no call; `facts_text` holds no `purpose` text and no outside investor name.
   Run `python -m pytest -q test_quarterly_evals.py test_quarterly_llm.py` from `ingest/` before
   changing models or prompts. Every synthetic rejection and acceptance case must pass. The
   offline suite checks the integration and validator. For an approved live comparison, record
   model, prompt version, completion and field acceptance rates, latency and token usage on
   the same sanitized inputs. Do not log request bodies or credentials.
6. Commit `feat: optional AI notes for the quarterly issue`.

Acceptance criteria
- [x] `pytest` green, `ruff` clean.
- [x] With a fake key (`sk-test-not-real`), no output line contains the key.
- [ ] After the user adds the secret, one real run stores `ai` with at least the headline, and
      the page shows the AI label; a second run with no new filings makes no call.

#### Milestone 20.6 — Docs and close-out
Status: done f6a15fd

Tasks
1. README: a short "Quarterly issue" section in simple English — what it is, that every number
   comes from the filings, that AI notes are optional and checked.
2. ARCHITECTURE.md: the quarterly branch in the pipeline diagram.
3. METHODOLOGY.md: each section in plain words — net buyers, the split rule, windows keyed on
   filing date, "no data" versus zero, planned versus discretionary sales.
4. This file, "Skipped on purpose": options in the issue; email or RSS; a per-manager issue;
   prices or returns; automatic back issues; a serif font.
5. Set each 20.x `Status:` line to `done <short sha>`.

Acceptance criteria
- [x] README, ARCHITECTURE.md, METHODOLOGY.md and CLAUDE.md each mention the quarterly issue.
- [x] Every 20.x `Status:` line is set.

## Doc specs

### README.md (humans)
Style: simple English. Short sentences. One idea per sentence. No run-on sentences. Explain a term the first time it appears.
Tone sample: "This site shows what big investors own. The data comes from SEC Form 13F filings. Funds file them every quarter."

Sections, in order:
1. **What this is** — 3 sentences.
2. **What 13F data is (and is not)** — bullets: quarterly; up to 45 days late; long positions only; no shorts; no cash; options are reported but puts are not shorts; values in dollars; **not investment advice**.
3. **Managers tracked** — 11 names, one line each with the person behind it and the cluster label.
4. **The signals** — one plain sentence per signal (13), e.g. "Consensus Buys: stocks that three or more managers bought or added in the same quarter."
5. **How it works** — the architecture block, then 4 short sentences. Say signals are computed once per quarter, not live.
6. **Set up your own copy** — Manual setup 1–9 in plain words. Say which values are secret and which are public.
7. **Run locally** — exact commands for `ingest/` and `web/`. PowerShell first, then bash.
8. **Add a manager** — edit `ingest/funds.json`, verify the CIK, run the ingest workflow.
9. **Tuning the signals** — `ingest/signals_config.json`, one line per knob.
10. **Sector data** — from security-master (SEC SIC codes mapped to sectors); funds are "ETF / Fund"; the cache keeps history from before 2026-10-19.
11. **License** — MIT.

The live site URL lives in the GitHub repo's own "website" field (repo Settings → homepage), not duplicated in the README.

### CLAUDE.md (dev agent; AGENTS.md is a symlink to it)
1. **Project** — 2 lines. "Read `docs/PLAN.md` first. Work one milestone at a time, in order. Do not start the next milestone until every AC box is checked."
2. **Stack** — Python 3.12 + edgartools + pandas + firebase-admin; Vite + React + TS + react-router + Tailwind v4 + shadcn/ui (7 components) + Recharts + Firebase JS; Firestore + GCS + Firebase Hosting; GitHub Actions.
3. **Commands** — ingest: venv, `pip install -r requirements.txt`, `pytest`, `python ingest.py --dry-run`; web: `npm i`, `npm run dev`, `npm run test`, `npm run build`; firebase: `npx firebase-tools deploy --only firestore:rules`. Dev machine is Windows / PowerShell.
4. **Public repo rules** — the secrets table; never commit `.env` or key files; never print secrets; key file lives outside the repo.
5. **Where logic lives** — all signal math in `ingest/derive.py`, thresholds in `ingest/signals_config.json`; the browser only formats and renders; the Firestore doc shapes in `docs/PLAN.md` are the contract between the two.
6. **Conventions** — files under ~300 lines; Python: typed pure functions in `derive.py`, no network in tests; TS strict; shadcn components only via `npx shadcn add` and only the 7 listed; no new dependency without adding it to `docs/PLAN.md` first; no `console.log` / debug prints in committed code.
7. **Git** — commit directly to `main`; conventional messages; run the milestone checks before committing; update the milestone `Status:` line in `docs/PLAN.md`.
8. **13F gotchas** — `putCall` is the option side; options use the underlying's CUSIP; puts are "Reported Put Exposure", never "short"; values are dollars since 2023; use `13F-HR` not `13F-HR/A`; status uses shares, change uses weight; edgartools column names vary — print and map.
9. **Stop and ask the user when** — a CIK name does not match; edgartools columns differ from the plan; any GCP permission error; a new dependency seems needed; any step needs the Firebase/GCP console; a signal definition in the plan is ambiguous.

## Reuse (do not re-implement)
- 13F fetching/parsing: `edgartools`. Aggregation: `pandas`. Cosine: `numpy` (comes with pandas).
- CUSIP -> composite FIGI: OpenFIGI (`enrich.openfigi_map`). FIGI or ticker -> ticker, CIK, SIC, sector: `security_master` (Milestone 19).
- 13D/13G listing and parsing: `edgartools` (`get_filings`, `edgar.beneficial_ownership.Schedule13D` / `Schedule13G`). XML header fields: stdlib `xml.etree`. No new dependency.
- Firestore + GCS: `firebase-admin` (Python), `firebase` (JS). Hosting deploy: `FirebaseExtended/action-hosting-deploy`.
- CLI plumbing shared by `ingest.py`, `ownership.py`, `insider.py`: `pipeline.py` (`edgar_login`, `init_firestore`, `gcs_bucket`, `step_summary`, `counts_line`; for the two daily logs `since`, `read_state`/`write_state`, `unseen`/`extend`, `index_rows`, `fetch_xml_rows`, `newest_first`, `publish`). Firestore batching: `store.commit_in_batches`, `store.records`.
- UI: shadcn/ui (table, tabs, badge, input, select, button, checkbox). Charts: `recharts`. Heatmap: CSS grid, no library.

## Verification (end to end)
1. `pytest ingest` and `npm run test` green.
2. `python ingest/ingest.py --dry-run` → every tracked manager (`ingest/funds.json`) × 12 quarters with tickers, sectors, and printed signal previews.
3. Full local run → Firestore docs and GCS objects as listed in Milestone 3 AC.
4. `npm run dev` → `/patterns`, `/managers`, `/manager/:cik`, `/stock/:symbol` all render from one read each; links cross-navigate; search works; 375 px has no page-level horizontal scroll.
5. Push to `main` → deploy green → site live → custom domain over HTTPS.
6. Manual ingest run → green; logs contain no secret values.
7. `git log -p` passes the secret scan.
8. `python ingest/ownership.py --dry-run` → prints the fetch window, new-filing counts, event/priority breakdown, unmatched-filer hints, and the 20 most recent events; writes nothing (Milestone 8.4/8.5).
9. `npm run dev` → `/ownership` renders the feed from one read, with working tab filters, search, and deep links; `/investor/:cik` and the new "Major Shareholders"/"Ownership Filings" sections all render; 375 px has no page-level horizontal scroll (Milestone 8.6).
10. Daily ownership workflow → green; write count stays small (< 300) once caught up; a `--rebuild` run stays under 15,000 writes (Milestone 8.5).

## Skipped on purpose (add when…)
- **Citadel / Millennium** — removed by the user; re-add only as manager pages with an `excludeFromSignals` flag.
- **Auto-clustering, Jaccard / sector similarity** — cosine + manual labels first.
- **Auth, Cloud SQL, BigQuery** — public data; BigQuery is one command over the Parquet when SQL is wanted.
- **More than 12 quarters** — the dollars/thousands boundary is the real limit; a 16th quarter back reaches 2022-09-30, which was filed in thousands and would need unit handling first.
- **GICS sectors** — SIC codes from the SEC are free and close enough; GICS needs a licence.
- **More shadcn components** — only when a listed view cannot be built with the 7.
- **Legacy `SC 13D` / `SC 13G` text filings (pre 2024-12-18)** — need an HTML/text parser; structured XML only for now.
- **Universe-wide 13G** — drop the roster filter in `ownership_fetch.list_filings` and add a passive-giant exclusion list (Vanguard, BlackRock, State Street, …) when wanted.
- **Item 4 purpose classification, feed pagination** — the purpose text is shown verbatim (truncated); the feed is one doc of `recent_events` rows.
- **Quarterly issue extras (Milestone 20)** — options and puts in the issue; email or RSS; a per-manager issue; prices or returns; automatic back issues (`quarterly.py --period` by hand); a serif headline font (a new dependency). Add each when someone asks for it.
- **A value floor for quarterly insider buys** — every open-market `P` trade counts, so small regular purchases (TSMC officers' monthly buys, dividend reinvestment at Simon Property) rank next to real conviction buys. Add a per-symbol minimum value when it gets in the way; it is a signal change, so decide it in section M first.
