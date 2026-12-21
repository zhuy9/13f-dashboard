"""Offline Form 4 replay against the pre-refactor implementation."""

import io
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from random import Random
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import TypeVar

import pandas as pd

ROOT = Path(__file__).resolve().parent
BASELINE = "b74f535"
REPEATS = 5
T = TypeVar("T")


def measure(fn: Callable[[], T]) -> tuple[T, float]:
    result = fn()  # warm caches
    times = []
    for _ in range(REPEATS):
        start = perf_counter()
        fn()
        times.append(perf_counter() - start)
    return result, median(times) * 1000


def workload() -> pd.DataFrame:
    raw = pd.read_csv(ROOT / "fixtures/insider_small.csv", dtype={"owner_cik": str, "issuer_cik": str})
    rng = Random(42)
    # Two long histories alongside many occasional filers. Keep the fixture's mix of codes in the tail.
    owners = [0] * 4000 + [1] * 2000 + [rng.randrange(2, 1002) for _ in range(4000)]
    rng.shuffle(owners)
    log = raw.iloc[[0 if owner < 2 else rng.randrange(len(raw)) for owner in owners]].reset_index(drop=True)
    log["owner_cik"] = [str(2000000 + owner) for owner in owners]
    log["owner_name"] = "Owner " + log["owner_cik"]
    log["accession"] = [f"{owner:010d}-26-{i:06d}" for i, owner in enumerate(owners)]
    log["url"] = "https://example.com/" + log["accession"]
    dates = pd.Timestamp("2025-09-01") + pd.to_timedelta([rng.randrange(450) for _ in owners], unit="D")
    log["transaction_date"] = dates.strftime("%Y-%m-%d")
    log["filed_at"] = (dates + pd.Timedelta(days=2)).strftime("%Y-%m-%d")
    log["shares"] = [rng.randrange(1, 100000) for _ in owners]
    log["value"] = log["shares"] * log["price"]
    return log


def replay(directory: Path) -> None:
    # A separate interpreter keeps baseline imports isolated from the working tree.
    sys.path.insert(0, str(directory))
    from insider_derive import people, trades
    from insider_store import build_people_docs

    cfg = json.loads((ROOT / "signals_config.json").read_text())["insider"]
    raw = workload()
    frame, trade_ms = measure(lambda: trades(raw, cfg, {}))
    rows, people_ms = measure(lambda: people(frame))
    tables = {"trades": frame, "people": rows}
    docs, doc_ms = measure(lambda: build_people_docs(tables, cfg, {"2000000"}))
    frame.to_pickle(directory / "trades.pkl")
    rows.to_pickle(directory / "people.pkl")
    (directory / "docs.json").write_text(json.dumps(docs, sort_keys=True, default=str))
    (directory / "times.json").write_text(json.dumps([trade_ms, people_ms, doc_ms]))


def compare(folder: Path) -> None:
    old, new = folder / "old", folder / "new"
    old.mkdir()
    new.mkdir()
    for module in ("insider_derive", "insider_store", "pipeline", "store"):
        source = subprocess.check_output(["git", "show", f"{BASELINE}:ingest/{module}.py"], cwd=ROOT)
        (old / f"{module}.py").write_bytes(source)
    for directory in (old, new):
        subprocess.run([sys.executable, __file__, str(directory)], check=True)
    for name in ("trades.pkl", "people.pkl"):
        pd.testing.assert_frame_equal(pd.read_pickle(old / name), pd.read_pickle(new / name), check_exact=True)
    if (old / "docs.json").read_bytes() != (new / "docs.json").read_bytes():
        raise AssertionError("Owner documents differ")
    before, after = [json.loads((d / "times.json").read_text()) for d in (old, new)]
    print(f"Equal outputs, median of {REPEATS} runs in ms, {BASELINE} vs working tree")
    for label, a, b in zip(["trades", "people", "one owner"], before, after, strict=True):
        print(f"{label}: {a:.2f} -> {b:.2f} ({a / b:.1f}x)")


def compression(log: pd.DataFrame, codec: str) -> None:
    encoded, write = measure(lambda: log.to_parquet(index=False, compression=codec))
    decoded, read = measure(lambda: pd.read_parquet(io.BytesIO(encoded)))
    pd.testing.assert_frame_equal(log.convert_dtypes(), decoded.convert_dtypes(), check_exact=True)
    print(f"{codec}: {len(encoded)} bytes, write {write:.2f} ms, read {read:.2f} ms")


if __name__ == "__main__":
    if len(sys.argv) == 2:
        replay(Path(sys.argv[1]))
    else:
        with TemporaryDirectory() as tmp:
            compare(Path(tmp))
        for codec in ["snappy", "zstd"]:
            compression(workload(), codec)
