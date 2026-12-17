import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pandas as pd
import pytest

from derive import derive_all
from enrich import attach
from store import (
    _build_manager_quarter_docs,
    _build_meta,
    _build_stock_docs,
    _build_stock_quarter_docs,
    _camel,
    _clean,
    commit_in_batches,
    prune_datasets,
    read_holder_counts,
    write_firestore,
)

FIXTURE = Path(__file__).parent / "fixtures" / "holdings_small.csv"
FUNDS = [
    {"cik": "1111111111", "short": "M1", "name": "M1 Capital", "cluster": "Beta"},
    {"cik": "2222222222", "short": "M2", "name": "M2 Capital", "cluster": "Beta"},
    {"cik": "3333333333", "short": "M3", "name": "M3 Capital", "cluster": "Beta"},
]
CFG = {
    "methodology_version": 2,
    "quarters": 2,
    "consensus_min_managers": 1,
    "high_conviction_min_weight": 0.2,
    "high_conviction_min_managers": 2,
    "sector_move_threshold": 0.005,
    "top_n": 25,
    "score": {"weight_scale": 0.05, "new_bonus": 0.5, "added_bonus": 0.25, "accumulation_scale": 0.02, "accumulation_cap": 3},
}


def test_camel_converts_snake_case():
    assert _camel("prev_weight") == "prevWeight"
    assert _camel("weight") == "weight"


def test_clean_converts_nested_keys_and_nan():
    assert _clean({"prev_weight": float("nan"), "nested": [{"sold_out": 1}]}) == {"prevWeight": None, "nested": [{"soldOut": 1}]}


@pytest.fixture
def tables():
    df = pd.read_csv(FIXTURE, dtype={"cik": str})
    df["put_call"] = df["put_call"].where(df["put_call"].notna(), None)
    df.loc[df["put_call"] == "", "put_call"] = None
    return derive_all(df, FUNDS, CFG)


def test_build_meta_shape(tables):
    source = {"commit": "a" * 40, "sectorScheme": "sic11-v2", "built": "2026-11-05", "legacyEntries": 1}
    tables["security_master"] = source
    meta = _build_meta(tables, FUNDS, tables["periods"])
    assert meta["latestPeriod"] == tables["periods"][-1]
    assert len(meta["managers"]) == 3
    assert "symbols" not in meta  # its own doc: every page reads meta/latest, only search needs symbols
    assert meta["clusters"][0]["commonHoldings"]  # camelCase, non-empty at latest period
    assert {"cik", "turnover", "top10Weight", "newHeldAfter4"} <= meta["copyability"][0].keys()
    assert meta["securityMaster"] == source


def test_symbols_get_their_own_doc(tables):
    db = _FakeDb({})

    write_firestore(db, tables, FUNDS, tables["periods"])

    assert {"symbol", "name", "sector"} <= published(db, "meta/symbols")["symbols"][0].keys()


def test_manager_quarter_doc_has_camelcase_and_sold_out_position(tables):
    docs = _build_manager_quarter_docs(tables, FUNDS)
    doc = docs["1111111111_2026-06-30"]
    assert doc["positions"][0]["sector"]  # the treemap reads it here, not from meta/latest
    assert doc["totalValue"] == 35000
    assert doc["counts"]["soldOut"] == 1
    sold_out_positions = [p for p in doc["positions"] if p["status"] == "SOLD_OUT"]
    assert len(sold_out_positions) == 1
    assert "prevWeight" in sold_out_positions[0]


def test_stock_doc_is_identity_and_trend_only(tables):
    """Holder tables live in stock_quarters/ alone -- the stock doc must not carry a second copy."""
    aaa = _build_stock_docs(tables)["AAA"]
    assert len(aaa["trend"]) == 2
    assert "latest" not in aaa


def test_stock_quarters_keep_historical_holders_and_do_not_fill_missing_periods(tables):
    docs = _build_stock_quarter_docs(tables, FUNDS)
    before, after = docs["AAA_2026-03-31"], docs["AAA_2026-06-30"]
    assert before["period"] == "2026-03-31"
    assert before["holders"] != after["holders"]
    assert "AAA_2025-12-31" not in docs
    assert after["options"]["calls"] == [{"cik": "1111111111", "short": "M1"}]


def published(db, path):
    dataset = db.written["meta/latest"]["datasetId"]
    return db.written[f"datasets/{dataset}/{path}"]


class _FakeDb:
    """Just enough Firestore for write_firestore: batched set/delete and id-only collection reads."""

    def __init__(self, existing: dict[str, list[str]]):
        self.existing, self.written, self.deleted, self.read = existing, {}, [], []

    def document(self, path):
        return path

    def batch(self):
        return SimpleNamespace(set=self.written.__setitem__, delete=self.deleted.append, commit=lambda: None)

    def collection(self, name):
        self.read.append(name)
        snaps = [SimpleNamespace(id=i, reference=i) for i in self.existing.get(name, [])]
        return SimpleNamespace(select=lambda _fields: SimpleNamespace(stream=lambda: snaps))


class _CountingDb:
    """Records how many documents went into each commit."""

    def __init__(self):
        self.commits: list[int] = []

    def document(self, path):
        return path

    def batch(self):
        docs: list[str] = []
        return SimpleNamespace(set=lambda ref, data: docs.append(ref), commit=lambda: self.commits.append(len(docs)))


def test_commit_in_batches_splits_on_size_not_only_on_count():
    """A Firestore commit is capped on total size as well as operation count, and at 12 quarters
    the size ceiling is the one hit first -- 400 manager_quarters docs is tens of MB and the
    server answers "400 Transaction too big"."""
    db = _CountingDb()
    one_mb = {"blob": "x" * 1_000_000}

    commit_in_batches(db, [(f"stocks/{i}", one_mb) for i in range(10)])

    assert sum(db.commits) == 10, "every document is written exactly once"
    assert len(db.commits) > 1, "10 MB cannot go in a single commit"
    assert max(db.commits) <= 4, "a commit must stay under the 4 MB ceiling"


def test_stock_doc_id_encodes_slash_matching_web_encodeuricomponent():
    # write_firestore() keys stocks/{doc_id} with quote(symbol, safe=""). A SPAC
    # unit/warrant ticker like "ABC/U" would otherwise split into a bad nested path.
    assert quote("ABC/U", safe="") == "ABC%2FU"
    assert quote("BRK.B", safe="") == "BRK.B"  # ordinary tickers are untouched


class _ReadDb:
    """Just enough Firestore for read_holder_counts: document(path).get() over a dict of docs."""

    def __init__(self, docs: dict):
        self.docs = docs

    def document(self, path):
        snap = SimpleNamespace(exists=path in self.docs, to_dict=lambda: self.docs[path])
        return SimpleNamespace(get=lambda: snap)


def test_holder_counts_doc_round_trips_to_the_map_ownership_reads(tables):
    db = _FakeDb({})

    write_firestore(db, tables, FUNDS, tables["periods"])

    doc = published(db, "meta/holder_counts")
    assert doc["period"] == tables["periods"][-1]
    assert all(row["n"] >= 1 for row in doc["counts"]), "a symbol nobody holds is left out, not stored as 0"
    assert read_holder_counts(_ReadDb(db.written)) == {row["symbol"]: row["n"] for row in doc["counts"]}


def test_read_holder_counts_is_none_not_empty_when_ingest_has_never_run():
    """{} would read as "held by nobody" downstream; the absent doc means "no answer yet"."""
    assert read_holder_counts(_ReadDb({})) is None


def test_holder_counts_reads_the_published_snapshot_not_a_stale_root_doc():
    docs = {
        "meta/latest": {"datasetId": "ready"},
        "datasets/ready/meta/holder_counts": {"counts": [{"symbol": "AAA", "n": 3}]},
        "meta/holder_counts": {"counts": [{"symbol": "OLD", "n": 9}]},
    }
    assert read_holder_counts(_ReadDb(docs)) == {"AAA": 3}


def test_manager_quarter_doc_lists_the_symbols_it_holds_options_on(tables):
    docs = _build_manager_quarter_docs(tables, FUNDS)
    assert docs["1111111111_2026-06-30"]["options"] == {"calls": ["AAA"], "puts": []}
    assert docs["1111111111_2026-03-31"]["options"] == {"calls": [], "puts": ["EEE"]}
    assert docs["2222222222_2026-06-30"]["options"] == {"calls": [], "puts": []}


class _DatasetsDb:
    """Just enough Firestore for prune_datasets: snapshot ids, each one's meta/symbols create
    time (None = a partial snapshot that never wrote it), and recursive_delete."""

    def __init__(self, born: dict):
        self.born, self.deleted = born, []

    def _ref(self, dataset_id):
        t = self.born[dataset_id]
        snap = SimpleNamespace(exists=t is not None, create_time=t and datetime(2026, 9, t, tzinfo=timezone.utc))
        symbols = SimpleNamespace(get=lambda: snap)
        return SimpleNamespace(id=dataset_id, collection=lambda name: SimpleNamespace(document=lambda doc: symbols))

    def collection(self, name):
        return SimpleNamespace(list_documents=lambda: [self._ref(i) for i in self.born])

    def recursive_delete(self, ref):
        self.deleted.append(ref.id)


def test_prune_keeps_the_newest_snapshots_and_never_the_current_one():
    db = _DatasetsDb({"old": 1, "partial": None, "prev": 8, "prev2": 9, "current": 16})

    deleted = prune_datasets(db, "current", keep=3)

    assert sorted(deleted) == sorted(db.deleted) == ["old", "partial"]


def test_prune_never_deletes_the_snapshot_readers_point_at():
    """Even when it sorts oldest -- here it has no meta/symbols -- meta/latest points there."""
    db = _DatasetsDb({"current": None, "old": 5})

    assert prune_datasets(db, "current", keep=1) == ["old"]


def test_unresolved_holdings_never_publish_cusips_in_paths_or_fields():
    rows = pd.read_csv(FIXTURE, dtype={"cik": str})
    tables = derive_all(attach(rows, {}, bytes(32)), FUNDS, CFG)
    db = _FakeDb({})
    dataset = write_firestore(db, tables, FUNDS, tables["periods"])
    assert any(path.startswith(f"datasets/{dataset}/stocks/_SEC") for path in db.written)
    published_data = json.dumps(db.written, default=str)
    for cusip in rows["cusip"].unique():
        assert cusip not in published_data
