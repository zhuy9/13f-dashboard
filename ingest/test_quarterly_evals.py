"""Offline acceptance corpus for changes to quarterly models, prompts and validators.

Run python -m pytest -q test_quarterly_evals.py test_quarterly_llm.py from ingest/.
Each candidate goes through the real request builder and validator with a fake transport.
"""

from copy import deepcopy

import pytest
import requests

from quarterly_llm import ai_notes
from quarterly_text import add_text
from test_quarterly_llm import CFG, GOOD, ISSUE, KEY, _post


@pytest.fixture(autouse=True)
def fake_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)


@pytest.mark.parametrize(
    "candidate",
    [
        "Managers bought ZZZZ",
        "B73: 77 buyers, 3 sellers",
        "B73: 3 buying, 7 selling",
        "B73: 7 buying, 3 selling. B51: 7 buying, 3 selling.",
        "Energy: +1.0 pts",
        "Tech: +2.0%",
        "M1 opened B51 at 5.0 pts",
        "SAL: 2 discretionary and 0 planned sellers, since it ended",
        "SAL: 2 discretionary and 1 planned sellers, since it ended",
        "SAL: 1 discretionary and 1 planned sellers, during the quarter",
        "B51: 13D new by M7, during the quarter",
        "B73 will rise",
        "Buy B73 now",
        "Managers bought B73 because earnings grew",
        "Managers went short B73",
        "B73: 7 buying, 3 selling. <script>alert(1)</script>",
        "B73: 7 buying, 3 selling. https://example.test",
    ],
)
def test_unsupported_claims_cannot_survive_in_any_field(candidate: str) -> None:
    notes = {section["id"]: candidate for section in ISSUE["sections"]}
    answer = {"headline": candidate, "lede": candidate, "notes": notes}
    assert ai_notes(ISSUE, CFG, None, post=_post(answer)) is None


def test_valid_digest_preserves_all_sections() -> None:
    notes = {section["id"]: section["summary"] for section in ISSUE["sections"]}
    answer = {"headline": ISSUE["headline"], "lede": ISSUE["lede"], "notes": notes}
    ai = ai_notes(ISSUE, CFG, None, post=_post(answer))
    assert ai is not None
    assert {field: ai[field] for field in answer} == answer


def test_missing_window_is_never_zero() -> None:
    issue = deepcopy(ISSUE)
    sales = next(s for s in issue["sections"] if s["id"] == "insider_sales")
    sales["noData"] = ["quarter"]
    sales["windowTotals"].pop("quarter", None)
    issue = add_text(issue, {"consensus_min_managers": 3, "high_conviction_min_weight": 0.03, "high_conviction_min_managers": 3})
    summary = next(s["summary"] for s in issue["sections"] if s["id"] == "insider_sales")
    assert "no data during the quarter" in summary
    answer = {"headline": GOOD["headline"], "lede": summary, "notes": {"insider_sales": summary.replace("no data", "0")}}
    ai = ai_notes(issue, CFG, None, post=_post(answer))
    assert ai is not None and ai["lede"] == summary and ai["notes"] == {}


def test_request_excludes_private_fields() -> None:
    issue = deepcopy(ISSUE)
    for section in issue["sections"]:
        for row in section["rows"]:
            row.update(
                purpose="private purpose", footnote="private footnote", owner_name="private person", issuer_name="private issuer"
            )
    post = _post(GOOD)
    ai_notes(issue, CFG, None, post=post)
    sent = post.calls[0]["json"]["messages"][0]["content"]
    assert "private" not in sent and "Some Filer LP" not in sent
    assert "an outside filer" in sent


def test_timeout_does_not_leak_request_details(capsys) -> None:
    def timeout(*args, **kwargs) -> None:
        raise requests.Timeout(KEY)

    assert ai_notes(ISSUE, CFG, None, post=timeout) is None
    output = capsys.readouterr()
    assert KEY not in output.out + output.err
