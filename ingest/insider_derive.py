"""Pure Form 4 derive functions: DataFrame in, DataFrame/dict out. No network, no Firestore."""

from datetime import timedelta
from typing import Optional

import pandas as pd

# Section K transaction-code -> kind table. Exhaustive: `kind()` falls back to OTHER for any
# code not listed here (J K L U V W Z I E H O).
CODE_KINDS: dict[str, str] = {
    "P": "BUY",
    "S": "SELL",
    "A": "AWARD",
    "M": "EXERCISE",
    "X": "EXERCISE",
    "F": "TAX",
    "G": "GIFT",
    "C": "CONVERSION",
    "D": "DISPOSITION_TO_ISSUER",
}

# What unlisted issuers (private BDCs, non-traded REITs) file as their trading symbol. Kept as a
# symbol, every such issuer merges into one fake stock -- 10 under "NONE" in the 2026-10 log.
_PLACEHOLDER_SYMBOLS = {"", "NONE", "N/A", "NA"}


def kind(code: str) -> str:
    return CODE_KINDS.get(code, "OTHER")


def _role(row: pd.Series) -> str:
    parts = []
    if row["is_officer"]:
        title = row.get("officer_title")
        parts.append(f"Officer ({title})" if isinstance(title, str) and title else "Officer")
    if row["is_director"]:
        parts.append("Director")
    if row["is_ten_pct_owner"]:
        parts.append("10% Owner")
    return ", ".join(parts) if parts else "Other"


def _first_buy_in_window(trades: pd.DataFrame, cfg: dict) -> pd.Series:
    """True when this BUY is the owner's first on this (owner_cik, issuer_cik) timeline within
    `first_buy_lookback_days`; null when the log does not reach back that far from `start_date`
    -- absence of evidence is not evidence, same rule as `status = null` in the 13F table."""
    lookback = timedelta(days=cfg["first_buy_lookback_days"])
    start_date = pd.Timestamp(cfg["start_date"])
    out = pd.Series([None] * len(trades), index=trades.index, dtype="object")

    keys = ["owner_cik", "issuer_cik"]
    day = "transaction_date"
    # Use row positions so concatenated logs can retain duplicate index labels.
    buys = trades[[*keys, day]].reset_index(drop=True).loc[trades["kind"].eq("BUY").to_numpy()].dropna()
    if buys.empty:
        return out
    # Same-day purchases share the previous distinct day. If that day is
    # outside the window, every older purchase is outside it too.
    days = buys.drop_duplicates().sort_values(day)
    previous = days.groupby(keys, sort=False)[day].shift()
    start = days[day] - lookback
    flags = pd.Series([None] * len(days), index=days.index, dtype=object)
    flags.loc[start >= start_date] = True
    flags.loc[previous >= start] = False
    flags.index = pd.MultiIndex.from_frame(days)
    out.iloc[buys.index] = flags.reindex(pd.MultiIndex.from_frame(buys)).to_numpy()
    return out


def _joint_filers(trades: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """(filer_group, is_primary). The group is the smallest owner CIK among owners linked by
    filing together: owners on one accession are linked, and links chain across accessions
    (min-label propagation until it settles). Primary is the accession's smallest owner CIK, so
    each transaction line has one primary copy. Integer codes sorted like the CIKs keep it fast.
    # ponytail: links never expire, so a consortium that filed jointly once is one buyer
    # everywhere; scope links to the issuer if that ever splits real separate buyers."""
    codes, ciks = pd.factorize(trades["owner_cik"], sort=True)
    filing = pd.factorize(trades["accession"])[0]
    own = pd.Series(codes, index=trades.index)
    is_primary = own.eq(own.groupby(filing).transform("min"))
    group = own
    while True:
        settled = group.groupby(filing).transform("min").groupby(codes).transform("min")
        if settled.equals(group):
            return pd.Series(ciks[settled.to_numpy()], index=trades.index), is_primary
        group = settled


def trades(transactions: pd.DataFrame, cfg: dict, holder_counts: Optional[dict[str, int]]) -> pd.DataFrame:
    out = transactions.copy()
    # A few real filers' transactionDate values carry a trailing UTC offset (e.g. "-05:00") on
    # what is otherwise always a bare calendar date -- keep only the YYYY-MM-DD prefix.
    out["transaction_date"] = pd.to_datetime(out["transaction_date"].astype(str).str[:10], format="%Y-%m-%d")
    # Here, not in parse_filing, so the rows already in the GCS log are fixed too.
    placeholder = out["symbol"].str.strip().str.upper().isin(_PLACEHOLDER_SYMBOLS)
    out.loc[placeholder, "symbol"] = "_ISSUER" + out.loc[placeholder, "issuer_cik"]

    out["kind"] = out["code"].map(kind)
    out["role"] = out.apply(_role, axis=1)
    out["is_open_market"] = out["code"].isin(["P", "S"])
    out["is_planned"] = out["aff10b5_one"] == True  # noqa: E712 -- must not conflate with NaN
    out["is_discretionary_sale"] = (out["code"] == "S") & (out["aff10b5_one"] == False)  # noqa: E712
    out["first_buy_in_window"] = _first_buy_in_window(out, cfg)
    out["holders13f"] = out["symbol"].map(holder_counts).fillna(0).astype(int) if holder_counts is not None else None
    # A joint Form 4 lists every reporting owner (a fund, its GP, the people behind it), and the
    # log holds each transaction once per owner. Counts use the group; sums and lists one copy.
    out["filer_group"], out["is_primary"] = _joint_filers(out)

    threshold = cfg["min_open_market_value"]
    meets_value = out["value"].fillna(0) >= threshold
    high = out["kind"].eq("BUY") & out["is_open_market"] & (meets_value | out["first_buy_in_window"].eq(True))
    medium = out["kind"].eq("BUY") | (out["is_discretionary_sale"] & meets_value)
    out["priority"] = "LOW"
    out.loc[medium, "priority"] = "MEDIUM"
    out.loc[high, "priority"] = "HIGH"

    out["transaction_date"] = out["transaction_date"].dt.strftime("%Y-%m-%d")
    return out


# Every table below is built from a list of row dicts; naming its columns keeps an empty one
# selectable -- a run whose new rows hold no open-market trade still builds every doc.
CLUSTER_COLS = ["symbol", "issuer_cik", "issuer_name", "buyer_count", "buyers", "window_days"]
SUMMARY_COLS = [
    "symbol", "issuer_cik", "issuer_name", "buyers", "sellers", "boughtShares", "soldShares", "boughtValue",
    "soldValue", "discretionarySellers", "plannedSellers", "lastTradeAt",
]  # fmt: skip
VS_13F_COLS = ["symbol", "issuer_cik", "issuer_name", "buyers", "boughtValue", "holders13f", "hasCluster"]
PEOPLE_COLS = [
    "owner_cik",
    "owner_name",
    "issuer_cik",
    "issuer_name",
    "symbol",
    "role",
    "buys",
    "sells",
    "net_shares",
    "last_trade_at",
]


def _window(trades: pd.DataFrame, days: int) -> tuple[pd.Series, pd.Timestamp, pd.Timestamp]:
    """Dates parsed, plus `[as_of - days, as_of]` anchored to the newest filing on file. Not the
    newest transaction date: one filer's typo (ALV reported a 2029-02-19 trade in March 2026)
    moved the window past every real trade and emptied clusters and vs_13f."""
    dates = pd.to_datetime(trades["transaction_date"])
    as_of = pd.to_datetime(trades["filed_at"]).max() if len(trades) else pd.Timestamp("1970-01-01")
    return dates, as_of - timedelta(days=days), as_of


def clusters(trades: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Per symbol, distinct buyers (filer groups) in the last `cluster_window_days`; kept when
    the count is >= `cluster_min_insiders`."""
    dates, window_start, as_of = _window(trades, cfg["cluster_window_days"])
    buys = trades[(trades["kind"] == "BUY") & dates.between(window_start, as_of)]

    rows = []
    for symbol, group in buys.groupby("symbol"):
        buyers = sorted(group["filer_group"].unique())
        if len(buyers) < cfg["cluster_min_insiders"]:
            continue
        meta = group.iloc[0]
        rows.append(
            {
                "symbol": symbol,
                "issuer_cik": meta["issuer_cik"],
                "issuer_name": meta["issuer_name"],
                "buyer_count": len(buyers),
                "buyers": buyers,
                "window_days": cfg["cluster_window_days"],
            }
        )
    return pd.DataFrame(rows, columns=CLUSTER_COLS)


def issuer_summary(trades: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Per symbol, over open-market rows only. Planned and discretionary sales are counted
    separately and never summed into one "insider selling" number."""
    market = trades[trades["is_open_market"] & trades["is_primary"]]
    rows = []
    for symbol, group in market.groupby("symbol"):
        buys = group[group["code"] == "P"]
        sells = group[group["code"] == "S"]
        meta = group.iloc[0]
        rows.append(
            {
                "symbol": symbol,
                "issuer_cik": meta["issuer_cik"],
                "issuer_name": meta["issuer_name"],
                "buyers": buys["filer_group"].nunique(),
                "sellers": sells["filer_group"].nunique(),
                "boughtShares": buys["shares"].sum(),
                "soldShares": sells["shares"].sum(),
                "boughtValue": buys["value"].sum(),
                "soldValue": sells["value"].sum(),
                "discretionarySellers": sells[sells["is_discretionary_sale"]]["filer_group"].nunique(),
                "plannedSellers": sells[sells["is_planned"]]["filer_group"].nunique(),
                "lastTradeAt": group["transaction_date"].max(),
            }
        )
    return pd.DataFrame(rows, columns=SUMMARY_COLS)


def vs_13f(trades: pd.DataFrame, clusters: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Symbols with >= 1 open-market BUY in `cluster_window_days` and `holders13f >= 1` --
    "insiders are buying something the tracked managers already own", the cross-pipeline table."""
    dates, window_start, as_of = _window(trades, cfg["cluster_window_days"])
    buys = trades[
        (trades["code"] == "P") & trades["is_primary"] & dates.between(window_start, as_of) & (trades["holders13f"] >= 1)
    ]

    clustered_symbols = set(clusters["symbol"])
    rows = []
    for symbol, group in buys.groupby("symbol"):
        meta = group.iloc[0]
        rows.append(
            {
                "symbol": symbol,
                "issuer_cik": meta["issuer_cik"],
                "issuer_name": meta["issuer_name"],
                "buyers": group["filer_group"].nunique(),
                "boughtValue": group["value"].sum(),
                "holders13f": int(meta["holders13f"]),
                "hasCluster": symbol in clustered_symbols,
            }
        )
    out = pd.DataFrame(rows, columns=VS_13F_COLS)
    return out.sort_values(["holders13f", "buyers", "boughtValue"], ascending=False).reset_index(drop=True)


def people(trades: pd.DataFrame) -> pd.DataFrame:
    """One row per (owner, issuer): role, buy/sell counts and net shares -- projected/grouped
    into `insider_issuers`/`insider_people` docs at the store layer."""
    if trades.empty:
        return pd.DataFrame(columns=PEOPLE_COLS)
    keys = ["owner_cik", "issuer_cik"]
    buys = trades["is_open_market"] & trades["code"].eq("P")
    sells = trades["is_open_market"] & trades["code"].eq("S")
    values = trades[keys].assign(
        transaction_date=pd.to_datetime(trades["transaction_date"]),
        buys=buys,
        sells=sells,
        bought=trades["shares"].where(buys, 0),
        sold=trades["shares"].where(sells, 0),
    )
    groups = values.groupby(keys)
    totals = groups[["buys", "sells", "bought", "sold"]].sum()
    totals["net_shares"] = totals.pop("bought") - totals.pop("sold")
    totals["last_trade_at"] = groups["transaction_date"].max().dt.strftime("%Y-%m-%d")
    # Keep the entire last row, including missing fields (groupby.last skips nulls).
    meta = trades[[*keys, "owner_name", "issuer_name", "symbol", "role"]].drop_duplicates(keys, keep="last")
    return totals.join(meta.set_index(keys)).reset_index()[PEOPLE_COLS]


def recent(trades: pd.DataFrame, n: int) -> pd.DataFrame:
    return trades[trades["is_primary"]].sort_values(["filed_at", "accession"], ascending=[False, False]).head(n)


def derive_all(transactions: pd.DataFrame, cfg: dict, holder_counts: Optional[dict[str, int]]) -> dict:
    t = trades(transactions, cfg, holder_counts)
    c = clusters(t, cfg)
    return {
        "transactions": transactions,
        "trades": t,
        "clusters": c,
        "issuer_summary": issuer_summary(t, cfg),
        "vs_13f": vs_13f(t, c, cfg),
        "people": people(t),
        "recent": recent(t, cfg["recent_trades"]),
    }
