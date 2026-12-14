"""Optional AI notes for the quarterly issue (docs/PLAN.md Milestone 20.5). The model only rewords
facts we hand it. Each field it returns is checked against those facts and dropped, never repaired,
on any failure. A missing key or a failed call means template text only, never a failed run."""

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from typing import Callable, Optional

import requests

from enrich import _HTTP
from quarterly_text import pct1, pp1

API_URL = "https://api.anthropic.com/v1/messages"
PROMPT_VERSION = "4"
MAX_CHARS = {"headline": 90, "lede": 400, "note": 240}
SYSTEM = (
    "Write a neutral SEC filing digest in plain text using only the supplied facts. "
    "Select complete sentences or compact row lines verbatim, without labels or bullets. "
    "Use the supplied headline or a single fact as headline. Choose complementary facts for the lede. "
    "For each optional note use only its own section. Omit unsupported notes. "
    "Preserve entities, counts, signs, units, roles, periods and missing data. "
    "Exclude causes, motives, opinions, predictions, advice and the word 'short'. "
    f"Character limits: headline {MAX_CHARS['headline']}, lede {MAX_CHARS['lede']}, note {MAX_CHARS['note']}."
)
ALLOWED_CAPS = {"SEC", "ETF", "CEO", "CFO", "US", "AI", "Q1", "Q2", "Q3", "Q4"}
BANNED = re.compile(
    r"\b(should|recommend\w*|advice|advis\w*|price target|guarantee\w*|will rise|will fall|undervalued"
    r"|overvalued|bullish|bearish|short|because|due to)\b",
    re.IGNORECASE,
)
THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}\b)")
CAPS = re.compile(r"\b[A-Z][A-Z0-9.\-]{1,6}\b")
MARKUP = re.compile(r"[<>`]|https?://|www\.|\]\(")
_WINDOW = {"quarter": "during the quarter", "since": "since it ended"}


def _row_line(id_: str, r: dict) -> str:
    """Symbols, roster names, sector names, counts and percents only. Never a 13D purpose, a
    footnote, a person, an issuer name or an outside investor's name."""
    when = _WINDOW.get(r.get("window"), "")
    match id_:
        case "bought" | "sold" | "split":
            return f"{r['symbol']}: {r['buyers']} buying, {r['sellers']} selling"
        case "new_positions":
            return f"{r['short']} opened {r['symbol']} at {pct1(r['weight'])}"
        case "conviction":
            return f"{r['symbol']}: {r['change'].lower()}, {r['managers']} managers"
        case "sectors":
            return f"{r['sector']}: {pp1(r['avgChange'])}"
        case "stakes":
            who = r["short"] if r["isRoster"] else "an outside filer"
            return f"{r['symbol']}: {r['form']} {r['event'].lower().replace('_', ' ')} by {who}, {when}"
        case "insider_buys":
            return f"{r['symbol']}: {r['buyers']} insider buyers, {when}"
        case "insider_sales":
            sellers = f"{r['discretionarySellers']} discretionary and {r['plannedSellers']} planned sellers"
            return f"{r['symbol']}: {sellers}, {when}"
        case "cross":
            return f"{r['symbol']}: {', '.join(r['signals'])}"
    return r.get("symbol", "")


def facts_text(issue: dict) -> str:
    """The model's only input, the hash input, and the validator's reference, all in one."""
    lines = [f"Issue: {issue['label']}", f"Headline: {issue['headline']}", f"Lede: {issue['lede']}"]
    for s in issue["sections"]:
        lines.append(f"\n[{s['id']}] {s['title']}: {s['summary']}")
        lines += [f"- {_row_line(s['id'], r)}" for r in s["rows"]]
    return "\n".join(lines)


def _claims(text: str) -> list[str]:
    """Compare complete statements so a count cannot migrate between symbols, roles or windows."""
    return re.split(r"\.\s+", THOUSANDS.sub("", text.strip().removesuffix(".")))


def _section_claims(section: dict) -> set[str]:
    name = section["id"]
    claims = set(_claims(section["summary"]))
    for index, row in enumerate(section["rows"]):
        claims.add(_row_line(name, row))
        if name in ("bought", "sold", "split"):
            symbol, buyers, sellers = row["symbol"], row["buyers"], row["sellers"]
            claims.add(f"{symbol}: {buyers} buyers, {sellers} sellers")
            claims.add(f"{symbol} had {buyers} buyers and {sellers} sellers")
            claims.add(f"{buyers} managers bought or added {symbol}, {sellers} trimmed or sold")
            if index == 0 and name in ("bought", "sold"):
                side, count = ("buying", buyers) if name == "bought" else ("selling", sellers)
                claims.add(f"{symbol} led with {count} managers {side}")
    return claims


def _check(value: object, claims: set[str], limit: int) -> Optional[str]:
    """Drop the entire field if even one statement lacks support."""
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        return None
    if MARKUP.search(value) or BANNED.search(value):
        return None
    if not set(_claims(value)) <= claims:
        return None
    if not set(CAPS.findall(value)) <= set(CAPS.findall(" ".join(claims))) | ALLOWED_CAPS:
        return None
    return value.strip()


def notes_schema(section_ids: list[str]) -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "headline": {"type": "string"},
            "lede": {"type": "string"},
            "notes": {
                "type": "object",
                "additionalProperties": False,
                "properties": {name: {"type": "string"} for name in section_ids},
            },
        },
        "required": ["headline", "lede", "notes"],
    }


def _completed_answer(data: dict) -> Optional[dict]:
    blocks = data.get("content")
    if data.get("stop_reason") != "end_turn" or not isinstance(blocks, list):
        return None
    texts = []
    for block in blocks:
        if not isinstance(block, dict):
            return None
        if block.get("type") == "text":
            texts.append(block.get("text"))
        elif block.get("type") not in ("thinking", "redacted_thinking"):
            return None
    if len(texts) != 1 or not isinstance(texts[0], str):
        return None
    answer = json.loads(texts[0])
    return answer if isinstance(answer, dict) else None


def _ask(post: Callable, key: str, cfg: dict, text: str, section_ids: list[str]) -> Optional[dict]:
    body = {
        "model": cfg["ai_model"],
        "max_tokens": cfg["ai_max_tokens"],
        "system": SYSTEM,
        "messages": [{"role": "user", "content": text}],
        "output_config": {"format": {"type": "json_schema", "schema": notes_schema(section_ids)}},
    }
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    try:
        resp = post(API_URL, headers=headers, json=body, timeout=60)
        data = resp.json() if "json" in resp.headers.get("content-type", "") else {}
        if not isinstance(data, dict):
            return None
        if resp.status_code != 200:
            error = data.get("error")
            kind = error.get("type") if isinstance(error, dict) else None
            suffix = f" {kind}" if isinstance(kind, str) and re.fullmatch(r"[a-z_]+_error", kind) and key not in kind else ""
            print(f"WARNING: AI notes skipped: HTTP {resp.status_code}{suffix}")
            return None
        return _completed_answer(data)
    except (requests.RequestException, ValueError) as e:
        print(f"WARNING: AI notes skipped: {type(e).__name__}")  # the type only: never the request
        return None


def ai_notes(issue: dict, cfg: dict, stored: Optional[dict], post: Callable = _HTTP.post) -> Optional[dict]:
    """The issue's `ai` field. Reuses `stored` when the facts, model and prompt version have not
    changed; None when there is no key, the call fails, or no field passes the checks."""
    text = facts_text(issue)
    digest = hashlib.sha256(f"{PROMPT_VERSION}\n{cfg['ai_model']}\n{text}".encode()).hexdigest()
    if stored and stored.get("factsHash") == digest:
        return stored
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        print("AI notes: ANTHROPIC_API_KEY is not set; template text only.")
        return None
    ids = [s["id"] for s in issue["sections"]]
    answer = _ask(post, key, cfg, text, ids)
    if answer is None:
        return None

    notes = answer["notes"] if isinstance(answer.get("notes"), dict) else {}
    sections = {s["id"]: _section_claims(s) for s in issue["sections"]}
    claims = set(_claims(issue["headline"]) + _claims(issue["lede"])).union(*sections.values())
    claims.update(_claims(issue["lede"].replace("managers have filed", "managers filed")))
    checked = {k: _check(v, sections[k], MAX_CHARS["note"]) for k, v in notes.items() if k in sections}
    ai = {
        "model": cfg["ai_model"],
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "factsHash": digest,
        "headline": _check(answer.get("headline"), claims, MAX_CHARS["headline"]),
        "lede": _check(answer.get("lede"), claims, MAX_CHARS["lede"]),
        "notes": {k: v for k, v in checked.items() if v},
    }
    kept = len(ai["notes"]) + bool(ai["headline"]) + bool(ai["lede"])
    print(f"AI notes: {kept} of {len(notes) + 2} fields passed the checks")
    return ai if kept else None
