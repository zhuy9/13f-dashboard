"""Stable public identifiers shared by holdings and ownership. Never publish the key."""

import hmac
import secrets

import pandas as pd
from google.api_core.exceptions import AlreadyExists


def symbol_key(db, *, persist: bool) -> bytes:
    ref = db.document("private/symbol_key")
    snap = ref.get()
    if not snap.exists:
        key = secrets.token_bytes(32)
        if not persist:
            return key
        try:
            ref.create({"key": key})
            return key
        except AlreadyExists:
            # Another pipeline initialized the same project between get and create.
            snap = ref.get()
    key = snap.get("key")
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError("Invalid private symbol key")
    return key


def fallback_symbol(cusip: str, key: bytes) -> str:
    return "_SEC" + hmac.digest(key, cusip.encode(), "sha256").hex()[:24].upper()


def migrate_symbols(filings: pd.DataFrame, key: bytes) -> set[str]:
    """Re-key historical ownership rows in place and flag pages for republication."""
    cusip = filings["cusip"]
    symbol = filings["symbol"].astype("string").str.strip().str.upper()
    legacy = cusip.notna() & ((symbol == "_" + cusip) | (symbol == cusip))
    if not legacy.any():
        return set()
    filings.loc[legacy, "symbol"] = cusip[legacy].map(lambda c: fallback_symbol(c, key))
    filings.loc[legacy, "ticker"] = None
    return set(filings.loc[legacy, "accession"])
