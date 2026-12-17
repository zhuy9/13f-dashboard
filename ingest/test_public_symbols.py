import json
from types import SimpleNamespace

import pandas as pd
import pytest
from google.api_core.exceptions import AlreadyExists

from enrich import attach
from ownership_store import build_feed, build_investor_docs, build_issuer_docs
from public_symbols import fallback_symbol, migrate_symbols, symbol_key
from test_ownership_store import CFG, FUNDS
from test_ownership_store import tables as ownership_tables


class KeyDocument:
    def __init__(self):
        self.data = {}

    def document(self, path):
        assert path == "private/symbol_key"
        return self

    def get(self):
        return SimpleNamespace(exists=bool(self.data), get=self.data.get)

    def create(self, data):
        assert not self.data
        self.data = data


def test_key_is_private_stable_and_never_created_by_dry_run():
    db = KeyDocument()
    assert len(symbol_key(db, persist=False)) == 32
    assert not db.data
    key = symbol_key(db, persist=True)
    assert key == symbol_key(db, persist=True) == symbol_key(db, persist=False)
    db.data["key"] = b"invalid"
    with pytest.raises(ValueError):
        symbol_key(db, persist=True)


def test_concurrent_first_publish_uses_the_winning_key():
    db = KeyDocument()

    def race(data):
        db.data = {"key": bytes(32)}
        raise AlreadyExists("created concurrently")

    db.create = race
    assert symbol_key(db, persist=True) == bytes(32)


def test_unresolved_symbols_are_stable_across_pipelines_and_distinct_by_security():
    a, b = "AAA000000", "BBB000000"
    rows = pd.DataFrame({"cusip": [a, b, a]})
    key = bytes(32)
    current = attach(rows, {a: {"ticker": a}, b: {"ticker": "_" + b}}, key)
    first, second, repeated = current["symbol"]
    assert first == repeated and first != second
    assert first != fallback_symbol(a, b"x" * 32)
    assert current["ticker"].isna().all()
    assert current["symbol"].str.fullmatch("_SEC[A-F0-9]{24}").all()
    legacy = pd.DataFrame(
        {
            "cusip": [a, b, None, a],
            "symbol": ["_" + a, b, "_ISSUER0000000001", "ABC"],
            "accession": ["1", "2", "3", "4"],
            "ticker": [None, b, None, "ABC"],
        }
    )
    assert migrate_symbols(legacy, key) == {"1", "2"}
    assert list(legacy["symbol"]) == [first, second, "_ISSUER0000000001", "ABC"]
    assert not migrate_symbols(legacy, key)


def test_ownership_public_documents_and_paths_exclude_fallback_cusips():
    tables = ownership_tables.__wrapped__()
    docs = [build_feed(tables, CFG), build_investor_docs(tables, FUNDS, CFG), build_issuer_docs(tables, CFG)]
    serialized = json.dumps(docs, default=str)
    for cusip in tables["filings"]["cusip"].dropna().unique():
        assert cusip not in serialized
