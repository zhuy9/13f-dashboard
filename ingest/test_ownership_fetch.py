import re
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from ownership_fetch import header_fields, list_filings, parse_filing

FIXTURES = Path(__file__).parent / "fixtures"
XML_13D = (FIXTURES / "ownership_13d.xml").read_text(encoding="utf-8")
XML_13G = (FIXTURES / "ownership_13g.xml").read_text(encoding="utf-8")

# Small, fixture-scaled config -- not the production signals_config.json values.
CFG = {"purpose_max_chars": 400}


def test_list_filings_keeps_a_roster_13g_even_when_the_subject_company_row_comes_first(monkeypatch):
    index = pd.DataFrame(
        [
            ("acc-roster-13g", "SCHEDULE 13G", 111, "Issuer Inc"),
            ("acc-roster-13g", "SCHEDULE 13G", 1791786, "Elliott"),
            ("acc-other-13g", "SCHEDULE 13G", 999, "Index Fund"),
            ("acc-13d", "SCHEDULE 13D/A", 333, "Issuer Three"),
            ("acc-13d", "SCHEDULE 13D/A", 888, "Anyone"),
        ],
        columns=["accession_number", "form", "cik", "company"],
    ).assign(filing_date="2026-11-12")
    monkeypatch.setattr("edgar.get_filings", lambda **kw: SimpleNamespace(to_pandas=lambda: index))

    out = list_filings([{"cik": "1791786"}], "2026-11-01", "2026-11-13")

    assert out["accession"].tolist() == ["acc-roster-13g", "acc-13d"]
    assert out.loc[0, "cik"] == 1791786


def test_header_fields_reads_amendment_and_previous_accession():
    assert header_fields(XML_13D) == ("0001791786", 3, "0000902664-23-002314")


def test_header_fields_no_amendment_no_previous_for_initial_filing():
    assert header_fields(XML_13G) == ("0001791786", None, None)


def test_parse_filing_13d_amendment():
    row = parse_filing(XML_13D, "SCHEDULE 13D/A", "0000919574-26-004169", "2026-06-30", "Elliott Investment Management L.P.", CFG)
    assert row["form"] == "13D"
    assert row["is_amendment"] is True
    assert row["pct"] == 64.7
    assert row["shares"] == 133241535
    assert row["issuer_cik"] == "0001829726"
    assert row["cusip"] == "89679M104"
    assert row["event_date"] == "2026-06-30"
    assert row["url"].endswith("0000919574-26-004169-index.html")


def test_parse_filing_13g_initial():
    row = parse_filing(XML_13G, "SCHEDULE 13G", "0000919574-26-005513", "2026-08-14", "Elliott Investment Management L.P.", CFG)
    assert row["form"] == "13G"
    assert row["is_amendment"] is False
    assert row["pct"] == 5.8
    assert row["purpose"] is None


def test_parse_filing_no_reporting_persons_gives_null_pct():
    xml_no_persons = re.sub(r"<reportingPersons>.*?</reportingPersons>", "", XML_13D, flags=re.DOTALL)
    row = parse_filing(
        xml_no_persons, "SCHEDULE 13D/A", "0000919574-26-004169", "2026-06-30", "Elliott Investment Management L.P.", CFG
    )
    assert row["pct"] is None
    assert row["shares"] is None
    # No reporting person carries the filer's CIK either, so identity falls back to the header.
    assert row["filer_cik"] == "0001791786"


def test_absent_ownership_totals_are_distinct_from_reported_zero():
    for xml, form, shares, pct in [
        (XML_13D, "SCHEDULE 13D/A", "aggregateAmountOwned", "percentOfClass"),
        (XML_13G, "SCHEDULE 13G", "reportingPersonBeneficiallyOwnedAggregateNumberOfShares", "classPercent"),
    ]:
        original = parse_filing(xml, form, "ACC", "2026-06-30", "Issuer", CFG)
        for tag, field, other in [(shares, "shares", "pct"), (pct, "pct", "shares")]:
            for replacement, expected in [("", None), (f"<{tag}>0</{tag}>", 0)]:
                changed = re.sub(f"<{tag}>[^<]*</{tag}>", replacement, xml)
                row = parse_filing(changed, form, "ACC", "2026-06-30", "Issuer", CFG)
                assert row[field] == expected
                assert row[other] == original[other]
