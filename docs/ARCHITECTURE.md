# Architecture

Two diagrams. The first shows which service does what. The second shows how
one piece of data — a stock a fund manager bought — travels from the SEC to
your screen.

## 1. System design

Who talks to whom, and where each piece runs.

```mermaid
flowchart TB
    REPO[("GitHub repo\n(public, main branch)")]

    subgraph GHA["GitHub Actions (free compute, runs the code)"]
        ING["Ingest workflow\nruns monthly, or by hand"]
        OWN["Ownership workflow\nruns daily, or by hand"]
        INS["Insider workflow\nruns daily, or by hand"]
        DEP["Deploy workflow\nruns on every push to main"]
    end

    subgraph EXT["Outside data sources"]
        EDGAR["SEC EDGAR\n13F + 13D/13G + Form 4 filings"]
        FIGI["OpenFIGI\nCUSIP to FIGI"]
        SM["security-master\nFIGI to ticker, issuer, sector"]
    end

    subgraph GCP["Google Cloud / Firebase"]
        FS[("Firestore\nsmall, ready-to-read documents")]
        GCS[("Cloud Storage\nraw filings + full data tables")]
        HOST["Firebase Hosting\nserves the website"]
    end

    VISITOR(["You, in a browser"])

    REPO -->|triggers| GHA
    ING -->|downloads filings| EDGAR
    ING -->|looks up FIGIs| FIGI
    ING -->|looks up tickers and sectors| SM
    ING -->|writes results| FS
    ING -->|writes archive| GCS
    ING -->|"commits data/last_ingest.json\n(keeps the schedule alive)"| REPO

    OWN -->|downloads new 13D/13G filings| EDGAR
    OWN -->|looks up tickers| SM
    OWN -->|writes events| FS
    OWN -->|writes archive| GCS

    INS -->|"downloads new Form 4 filings\n(issuers a tracked manager holds)"| EDGAR
    INS -->|looks up CIKs| SM
    INS -->|writes trades| FS
    INS -->|writes archive| GCS

    DEP -->|builds web/ and publishes it| HOST

    VISITOR -->|opens the site| HOST
    VISITOR -->|"each page does 1 read"| FS
```

**In plain words:**

- **GitHub Actions** is the only compute. Nothing runs on a server around the
  clock. Four jobs live there: three fetch and process data, the fourth
  builds and publishes the website.
- The **ingest job** runs once a month (or whenever someone triggers it by
  hand). It talks to SEC EDGAR, OpenFIGI and security-master, then writes its results to
  Firestore and Cloud Storage.
- The **ownership job** runs once a day. It checks SEC EDGAR for new
  Schedule 13D/13G filings and writes the events it finds to Firestore and
  Cloud Storage, the same way the ingest job does.
- The **insider job** runs once a day, on its own schedule so it never
  contends with the ownership job. It checks SEC EDGAR for new Form 4
  filings, but only for issuers a tracked manager currently holds — Form 4
  volume (~500 filings a day, universe-wide) is too large to fetch in full
  on this budget.
- The **deploy job** runs every time code is pushed to `main`. It builds the
  website and publishes it to Firebase Hosting.
- **Firestore** holds small, pre-computed documents — one per page, roughly.
  The browser never asks Firestore to calculate anything; the numbers are
  already there. The one deliberate extra is the list of every stock
  symbol. It lives in its own document and is fetched only when someone
  clicks into the search box, so the document every page loads stays small.
- **Cloud Storage** is the archive: the raw filings as downloaded, plus every
  derived table as a file, in case anyone wants to reprocess the data later
  (with BigQuery, for example).
- The **browser never talks to GitHub Actions or Cloud Storage** — only to
  Firebase Hosting (for the app) and Firestore (for data).

## 2. Data flow / pipeline

What happens to one row of data, from a filing on SEC's website to a number
on your screen.

```mermaid
flowchart LR
    A["SEC EDGAR\n13F-HR filing (XML)\none per manager, per quarter"]

    A -->|"fetch.py\ndownload + parse"| B["Base table\none row per manager x\nstock x quarter"]

    C["OpenFIGI\nCUSIP -> FIGI"] -->|"enrich.py"| B
    D["security-master\nFIGI -> ticker, issuer, sector"] -->|"enrich.py"| B

    B -->|"derive.py\npure math, no network calls"| E["13 signal tables\npositions, sector exposure,\nconsensus buys/exits,\nsimilarity, and more"]

    E -->|"store.py"| F[("Firestore\n6 document types")]
    E -->|"store.py"| G[("Cloud Storage\narchive")]

    F -->|"1 read per page,\nalready-computed numbers"| H["Website\nformats and displays only"]
```

**In plain words, stage by stage:**

1. **Fetch** (`ingest/fetch.py`) — Every quarter, each tracked manager (see
   `ingest/funds.json`) files a 13F with the SEC. It lists every stock and
   option they hold, identified by a CUSIP code (not a ticker). `fetch.py`
   downloads the last 12 filings per manager and turns each one into plain
   rows: manager, quarter, CUSIP, dollar value, share count, and whether
   it's a put, a call, or a normal holding.
2. **Enrich** (`ingest/enrich.py`) — A CUSIP alone isn't useful to a reader.
   This step turns the CUSIP into a FIGI (via OpenFIGI), then looks the
   FIGI up in security-master, an open dataset of US-listed securities, for
   the ticker, the issuer's SEC identifiers and the sector. It caches those
   lookups in Firestore so they're never looked up twice, and a stock that
   left the market before security-master began keeps its cached entry.
3. **Derive** (`ingest/derive.py`) — This is where every signal on the site
   gets computed: how much a manager's position changed quarter over
   quarter, which stocks multiple managers bought at once, how similar two
   managers' portfolios are, and so on. These are plain functions — data in,
   data out — with no network calls, so they're fully covered by tests.
4. **Store** (`ingest/store.py`) — The results are shaped into exactly what
   each web page needs (one Firestore document per page, roughly) and
   written in batches. A full copy of every table also goes to Cloud Storage
   as an archive.
5. **Display** (`web/src/*`) — The website reads one Firestore document per
   page and renders it. Clicking a column header re-orders the rows already
   on screen — it never asks Firestore for new numbers, and it never
   calculates a signal for default views. Custom manager/style subsets are the explicit exception: they aggregate the selected manager-quarter documents using published thresholds. If a number looks wrong, the fix is always in
   `derive.py`, never in the browser code.

The 13D/13G pipeline (`ingest/ownership*.py`) runs the same way, on its own
daily schedule, keyed by filing instead of by quarter:

```mermaid
flowchart LR
    A["SEC EDGAR\n13D/13G filing (structured XML)\none per crossing of 5% ownership"]

    A -->|"ownership_fetch.py\ndownload + parse"| B["New filing rows\none per accession"]

    B -->|"merge with GCS state\n(every filing ever seen)"| C["Full filing history"]

    C -->|"ownership_derive.py\npure math, no network calls"| D["Events: new, increased,\ndecreased, exited, switched, updated"]

    H[("Firestore\nmeta/holder_counts\nwritten by the 13F pipeline")] -->|"read once per run"| C

    D -->|"ownership_store.py"| E[("Firestore\nfeed, per-stock, per-investor docs")]
    D -->|"pipeline.py"| F[("Cloud Storage\narchive")]

    E -->|"1 read per page"| G["Website\nOwnership page, stock page,\nmanager/investor page"]
```

The insider pipeline (`ingest/insider*.py`) runs the same shape again, daily,
scoped to a universe that moves with the 13F quarter instead of covering
every filer:

```mermaid
flowchart LR
    A["SEC EDGAR\nForm 4/4-A filing (structured XML)\none per insider transaction report"]

    H2[("Firestore\nmeta/holder_counts\nwritten by the 13F pipeline")] -->|"read once per run,\nscopes which issuers get fetched"| B

    A -->|"insider_fetch.py\ndownload + parse"| B["New transaction rows\none per (transaction line, reporting owner)"]

    B -->|"merge with GCS state\n(every transaction ever seen)"| C["Full transaction history"]

    C -->|"insider_derive.py\npure math, no network calls"| D["Trades: kind, role, priority,\nclusters, vs-13F overlap"]

    D -->|"insider_store.py"| E[("Firestore\nfeed, per-issuer, per-person docs")]
    D -->|"pipeline.py"| F[("Cloud Storage\narchive")]

    E -->|"1 read per page"| G["Website\nInsiders page, stock page,\ninsider person page"]
```

Unlike the ownership pipeline, the join with `meta/holder_counts` happens
**before** the fetch, not after: it decides which issuers' Form 4 filings get
downloaded at all, since fetching every issuer's insider filings is not
fetchable on this budget. If that document is missing, the insider pipeline
stops with an error rather than guessing at a universe-wide fetch.

The quarterly issue (`ingest/quarterly*.py`) is the one place the three
pipelines are combined into a single document. It runs as the last step of
the monthly ingest job, reads only what the pipelines already stored, and
makes no SEC request:

```mermaid
flowchart LR
    A[("Cloud Storage\n13F Parquet for the quarter")] --> D
    B[("Cloud Storage\n13D/13G log")] -->|"ownership_derive.events"| D
    C[("Cloud Storage\nForm 4 log")] -->|"insider_derive.trades"| D
    M[("Firestore\nmeta/latest")] -->|"which quarter, coverage,\nstale-table check"| D

    D["quarterly_derive.py\ncounts and sums only"] --> T["quarterly_text.py\ntemplate sentences"]
    T -->|"optional"| L["quarterly_llm.py\nAI notes, each field checked"]
    T --> E[("Firestore\nquarterly/{period}, quarterly/index")]
    L --> E
    E -->|"2 reads per page"| G["Website\nQuarterly page"]
```

If any 13F table is missing or older than the published snapshot, the run
stops before writing anything.

The website never mixes the three pipelines' data at read time — a stock page
does up to three separate one-document reads (13F holders, 13D/13G
shareholders, Form 4 insiders) and renders whichever ones exist.

All three meet at one join, and it happens in the pipeline, not the browser:
the 13F run writes `meta/holder_counts` (how many tracked managers hold each
stock). The daily ownership run reads it once per run so every event can say
what it landed on top of — "a 13D on a stock 5 tracked managers already
own". The daily insider run reads the same document once per run too, but
uses it twice: first to decide which issuers' Form 4 filings to fetch at
all, then to stamp that same `holders13f` count onto every trade.

## Publication and recovery

The 13F writer stages immutable documents under `datasets/{datasetId}/`, then switches
`meta/latest.datasetId` only when every write succeeds. The browser pins that dataset for
its session. A failed run leaves the previous dataset available. Stock history is stored
as one `stock_quarters/{symbol}_{period}` document per quarter.

Ownership writes the affected issuer/investor pages and then the feed before advancing
its GCS checkpoint. If publication fails, a normal retry fetches and republishes those
filings. After each successful publish, the ingest keeps the newest 3 snapshots, so a tab left
open across an ingest still resolves, and deletes the older ones.

## Why it's built this way

13F data changes four times a year, and only shortly after each quarter
closes. There's no reason to keep a server running, and no reason to compute
anything while a visitor is looking at the page — so the expensive work
(downloading, cleaning, and computing) happens once, on a schedule, and the
website just reads the answer.

### Offline Form 4 benchmark

From `ingest`, run `python bench_insider.py` with the ingest dependencies installed
and commit `b74f535` available locally. The script extracts the pre-refactor modules
with `git show` into a temporary directory and runs each version in a separate
interpreter. Both use the current fixture and insider configuration. It checks
the complete trade and people tables and one capped owner document for equality
before reporting median wall times over five runs after warm-up.

The seeded 10,000-row stress test mixes two owners with 4,000 and 2,000 buys
with 4,000 transactions spread across occasional filers. It also compares
Snappy and Zstandard in-memory Parquet sizes and read/write times, checking
both round trips. These synthetic results do not estimate production traffic,
cloud latency, or the distribution of actual filing histories.
