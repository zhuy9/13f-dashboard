"""Offline scaled fixture replay. Run from ingest with python bench_insider.py."""

import hashlib
import io
import json
from time import perf_counter, process_time

import pandas as pd

from insider_derive import _first_buy_in_window, people, trades
from insider_store import build_people_docs
from test_insider_derive import CFG, FIXTURE, STR_COLS


def measure(label: str, fn):
    wall, cpu = perf_counter(), process_time()
    result = fn()
    elapsed, used = perf_counter() - wall, process_time() - cpu
    data = result.to_json() if hasattr(result, "to_json") else json.dumps(result, default=str, sort_keys=True)
    print(label, f"{elapsed:.5f}s wall {used:.5f}s CPU", hashlib.sha256(data.encode()).hexdigest()[:16])
    return result


if __name__ == "__main__":
    base = trades(pd.read_csv(FIXTURE, dtype=STR_COLS), CFG, {})
    copies = 1821 // base.symbol.nunique()
    frame = pd.concat([base] * copies, ignore_index=True)
    suffix = (frame.index // len(base)).astype(str)
    for col in ["owner_cik", "issuer_cik", "symbol", "accession"]:
        frame[col] = frame[col] + "_" + suffix
    print(len(frame), frame.symbol.nunique(), frame.owner_cik.nunique())
    dated = frame.assign(transaction_date=pd.to_datetime(frame.transaction_date))
    measure("buy history", lambda: _first_buy_in_window(dated, CFG))
    rows = measure("people", lambda: people(frame))
    measure(
        "one owner",
        lambda: build_people_docs({"trades": frame, "people": rows}, {"max_trades_per_doc": 500}, {frame.owner_cik.iloc[0]}),
    )
    raw = pd.read_csv(FIXTURE, dtype=STR_COLS)
    log = pd.concat([raw] * copies, ignore_index=True)
    for col in ["owner_cik", "issuer_cik", "symbol", "accession"]:
        log[col] = frame[col]
    for codec in ["snappy", "zstd"]:
        encoded = log.to_parquet(index=False, compression=codec)
        print(codec, len(encoded), "bytes")
        pd.testing.assert_frame_equal(log.convert_dtypes(), pd.read_parquet(io.BytesIO(encoded)).convert_dtypes())
