"""One-time post-rebuild cleanup. Preview by default. Never log identifiers."""

import argparse
import re
from urllib.parse import quote, unquote

from dotenv import load_dotenv

from ownership_store import STATE_BLOB
from pipeline import HERE, gcs_bucket, init_firestore, read_state


def contains_identifier(value: object, known: set[str]) -> bool:
    if isinstance(value, dict):
        return any(contains_identifier(v, known) for v in value.values())
    if isinstance(value, list):
        return any(contains_identifier(v, known) for v in value)
    return isinstance(value, str) and any(
        token.removeprefix("_") in known for token in re.findall(r"[A-Z0-9_@*#]+", value.upper())
    )


def replacements(doc: dict, history: dict[str, tuple[str, str]]) -> set[str]:
    """Require every archived event to corroborate this identifier and its replacement."""
    events = doc.get("events", [])
    targets = set()
    for event in events:
        pair = history.get(event.get("accession"))
        if not pair or doc["symbol"].removeprefix("_") != pair[0] or pair[1] in (pair[0], "_" + pair[0]):
            return set()
        targets.add(pair[1])
    return targets


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="delete verified obsolete issuer pages")
    parser.add_argument("--verify", action="store_true", help="fail if cleanup is incomplete")
    args = parser.parse_args()
    load_dotenv(HERE / ".env")
    db = init_firestore()
    if not db.document("meta/latest").get().get("datasetId").startswith("v2-"):
        raise SystemExit("Publish the v2 holdings snapshot first.")
    log = read_state(gcs_bucket("ownership"), STATE_BLOB)
    if log is None or log.empty:
        raise SystemExit("Missing ownership history.")
    history = {r.accession: (r.cusip, r.symbol) for r in log.dropna(subset=["cusip"]).itertuples()}
    if any(s in (c, "_" + c) for c, s in history.values()):
        raise SystemExit("Rebuild ownership first.")
    known = {ref.id for ref in db.collection("securities").list_documents()}
    known.update(c for c, _ in history.values())
    affected = [s.id for s in db.collection("quarterly").stream() if contains_identifier(s.to_dict(), known)]
    if affected:
        print("Review quarterly documents before cleanup:", ", ".join(affected))
        return 1

    issuers = db.collection("ownership_issuers")
    active = set(log["symbol"])
    pending = []
    skipped = 0
    for ref in issuers.list_documents():
        symbol = unquote(ref.id)
        if symbol.removeprefix("_") not in known:
            continue
        snap = ref.get()
        doc = snap.to_dict() or {}
        targets = replacements(doc, history) if doc.get("symbol") == symbol and symbol not in active else set()
        if not targets or not all(
            (issuers.document(quote(t, safe="")).get().to_dict() or {}).get("symbol") == t for t in targets
        ):
            skipped += 1
            continue
        pending.append(snap)
    print(f"Verified obsolete pages: {len(pending)}. Ambiguous pages retained: {skipped}.")
    if args.apply:
        for snap in pending:
            snap.reference.delete(option=db.write_option(last_update_time=snap.update_time))
        print(f"Deleted {len(pending)} obsolete pages.")
    return int(skipped > 0 or (args.verify and bool(pending)))


if __name__ == "__main__":
    raise SystemExit(main())
