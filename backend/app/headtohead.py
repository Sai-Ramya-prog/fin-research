"""
app/headtohead.py
─────────────────────────────────────────────────────────────────────────────
Head to head: compare two analysed reports and say who is better at what.

The split of work is the safety rule of this module:

  CODE decides   the winner of every area, from verified ratios only, and the
                 tally. The model cannot change a winner.
  MODEL explains a one-line reason per area, a two-sentence bottom line and a few
                 strengths and watch-outs per company. If it fails, the page still
                 gets the code-made scoreboard (``ai=False``).

Only verified numbers are used. A missing number leaves that area out of the
score. Amounts are never compared (different currencies), only ratios.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from app import llm
from app.db.models import Document, Metric, RedFlag
from app.embeddings import QuotaExhaustedError

logger = logging.getLogger(__name__)

PROMPT_VERSION = 1
SLIGHT_GAP = 0.10          # a lead of 10% or less is called "slight"
SEVERITY_WEIGHT = {"High": 3, "Medium": 2, "Low": 1}
MAX_NOTES = 4


@dataclass(frozen=True)
class Area:
    key: str
    label: str
    metric: str          # ratio name in the metrics table ("red_flag_score" is computed here)
    higher: bool         # True when a bigger number is better


AREAS: tuple[Area, ...] = (
    Area("profitability", "Profitability", "net_margin_pct", True),
    Area("operating_efficiency", "Operating efficiency", "operating_margin_pct", True),
    Area("sales_growth", "Sales growth", "revenue_growth_pct", True),
    Area("profit_momentum", "Profit momentum", "net_profit_growth_pct", True),
    Area("returns_to_owners", "Returns to owners", "roe_pct", True),
    Area("debt_safety", "Debt safety", "debt_to_equity", False),
    Area("short_term_safety", "Short-term safety", "current_ratio", True),
    Area("earnings_quality", "Earnings quality", "ocf_to_net_profit", True),
    Area("red_flags", "Red flags", "red_flag_score", False),
)
AREA_BY_KEY = {a.key: a for a in AREAS}


# ── output shape (also the saved shape) ───────────────────────────────────────

Winner = Literal["a", "b", "even", "none"]


class SideInfo(BaseModel):
    document_id: str
    company: str
    year: Optional[int] = None


class AreaResult(BaseModel):
    key: str
    label: str
    winner: Winner
    lead: Optional[Literal["clear", "slight"]] = None
    why: str


class Notes(BaseModel):
    strengths: list[str] = Field(default_factory=list)
    watch_outs: list[str] = Field(default_factory=list)


class Tally(BaseModel):
    a: int = 0
    b: int = 0
    even: int = 0


class HeadToHead(BaseModel):
    a: SideInfo
    b: SideInfo
    bottom_line: str
    areas: list[AreaResult]
    tally: Tally
    a_notes: Notes
    b_notes: Notes
    ai: bool = True                 # False when the model could not be used
    notice: Optional[str] = None
    cached: bool = False
    model: Optional[str] = None


# ── what the model returns ────────────────────────────────────────────────────

class ReasonOut(BaseModel):
    key: str
    why: str


class CompanyNotesOut(BaseModel):
    strengths: list[str] = Field(default_factory=list)
    watch_outs: list[str] = Field(default_factory=list)


class AnalysisOut(BaseModel):
    bottom_line: str
    reasons: list[ReasonOut] = Field(default_factory=list)
    company_a: CompanyNotesOut = Field(default_factory=CompanyNotesOut)
    company_b: CompanyNotesOut = Field(default_factory=CompanyNotesOut)


# ── facts about one side ──────────────────────────────────────────────────────

@dataclass
class Side:
    document_id: str
    company: str
    year: Optional[int]
    values: dict[str, Optional[float]]       # area key -> number (None = not reported)
    flags: list[dict[str, str]]              # {"severity": ..., "what": ...}


def _name(doc: Document) -> str:
    return doc.company or doc.filename


def load_side(db, doc: Document) -> Side:
    """Verified numbers for the report's latest year, plus its red flags."""
    rows = db.query(Metric).filter(Metric.document_id == doc.id, Metric.status == "verified").all()
    years = [r.year for r in rows if r.year is not None]
    year = max(years) if years else doc.fiscal_year
    latest = {r.name: float(r.value) for r in rows if r.year == year and r.value is not None}

    flags = [
        {"severity": f.severity, "what": (f.title or f.type or "").strip()}
        for f in db.query(RedFlag).filter(RedFlag.document_id == doc.id).all()
    ]
    score: Optional[float] = None
    if doc.red_flag_status == "done":
        score = float(sum(SEVERITY_WEIGHT.get(f["severity"], 1) for f in flags))

    values: dict[str, Optional[float]] = {}
    for area in AREAS:
        values[area.key] = score if area.metric == "red_flag_score" else latest.get(area.metric)
    return Side(str(doc.id), _name(doc), year, values, flags)


# ── the scoring (code only) ───────────────────────────────────────────────────

def decide(area: Area, a: Optional[float], b: Optional[float]) -> tuple[Winner, Optional[str]]:
    """Who is ahead in one area, and whether the lead is clear or slight."""
    if a is None or b is None:
        return "none", None
    if area.metric == "debt_to_equity":
        # negative equity makes the ratio meaningless: treat it as the worst case
        a = float("inf") if a < 0 else a
        b = float("inf") if b < 0 else b
    if a == b:
        return "even", None
    a_ahead = a > b if area.higher else a < b
    big = max(abs(a), abs(b))
    gap = 1.0 if big == float("inf") else abs(a - b) / big
    return ("a" if a_ahead else "b"), ("slight" if gap <= SLIGHT_GAP else "clear")


def score(a: Side, b: Side) -> list[tuple[Area, Winner, Optional[str]]]:
    return [(area, *decide(area, a.values[area.key], b.values[area.key])) for area in AREAS]


# ── the facts the model sees, and their fingerprint ───────────────────────────

def facts_for_prompt(a: Side, b: Side, scored) -> dict[str, Any]:
    def who(w: Winner) -> str:
        return {"a": a.company, "b": b.company, "even": "even", "none": "no data"}[w]

    return {
        "company_a": {"name": a.company, "year": a.year},
        "company_b": {"name": b.company, "year": b.year},
        "areas": [
            {"key": area.key, "label": area.label, "better_is": "higher" if area.higher else "lower",
             a.company: a.values[area.key], b.company: b.values[area.key],
             "winner": who(w), "lead": lead}
            for area, w, lead in scored
        ],
        "red_flags": {a.company: a.flags, b.company: b.flags},
    }


def fingerprint(facts: dict[str, Any]) -> str:
    raw = json.dumps({"v": PROMPT_VERSION, "facts": facts}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


SYSTEM = (
    "You are a careful financial analyst writing for a beginner. Two companies are compared from their "
    "annual reports. For every area the WINNER IS ALREADY DECIDED by code: never change it and never argue with it.\n"
    "Write:\n"
    "- reasons: for each area whose winner is a company, ONE sentence (at most 22 words) saying in plain words why "
    "that company is ahead. If lead is 'slight', say it is only slightly ahead. If the winner is 'even', say they are level. "
    "Skip areas whose winner is 'no data'. Use the area key exactly as given.\n"
    "- bottom_line: at most two sentences that sum up the comparison. Do not tell anyone to buy or sell.\n"
    "- company_a and company_b: 2 to 4 strengths and 2 to 4 watch-outs each, at most 10 words per bullet. "
    "Use the red flags and the areas where that company is behind.\n"
    "Rules: use ONLY the facts given. Do not quote percentages or figures. Do not mention currencies or amounts. "
    "Do not invent anything about the business. Plain words, no jargon."
)


def explain(a: Side, b: Side, scored) -> AnalysisOut:
    user = json.dumps(facts_for_prompt(a, b, scored), default=str)
    return llm.call_structured(AnalysisOut, SYSTEM, user)


# ── putting it together ───────────────────────────────────────────────────────

def _clean(text: Any, limit: int) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _plain_why(area: Area, w: Winner, lead: Optional[str], a: Side, b: Side) -> str:
    """Code-made sentence, used when there is no model text for an area."""
    if w == "none":
        missing = [s.company for s in (a, b) if s.values[area.key] is None]
        return f"Not reported for {' and '.join(missing)}, so it is left out of the score."
    if w == "even":
        return "Both companies are level here."
    name = a.company if w == "a" else b.company
    return f"{name} is {'slightly ' if lead == 'slight' else ''}ahead on {area.label.lower()}."


def _notes(raw: Optional[CompanyNotesOut]) -> Notes:
    if raw is None:
        return Notes()
    clean = lambda items: [c for c in (_clean(i, 120) for i in items) if c][:MAX_NOTES]
    return Notes(strengths=clean(raw.strengths), watch_outs=clean(raw.watch_outs))


def compose(a: Side, b: Side, scored, analysis: Optional[AnalysisOut], notice: Optional[str] = None) -> HeadToHead:
    reasons = {r.key: _clean(r.why, 200) for r in (analysis.reasons if analysis else []) if r.key in AREA_BY_KEY}
    areas = []
    tally = Tally()
    for area, w, lead in scored:
        if w == "a":
            tally.a += 1
        elif w == "b":
            tally.b += 1
        elif w == "even":
            tally.even += 1
        # "no data" always uses the code sentence, so the model cannot invent a reason for it
        why = reasons.get(area.key) if w in ("a", "b", "even") else None
        areas.append(AreaResult(key=area.key, label=area.label, winner=w, lead=lead,
                                why=why or _plain_why(area, w, lead, a, b)))

    bottom = _clean(analysis.bottom_line, 400) if analysis else ""
    if not bottom:
        bottom = f"{a.company} is ahead in {tally.a} areas and {b.company} in {tally.b}."

    return HeadToHead(
        a=SideInfo(document_id=a.document_id, company=a.company, year=a.year),
        b=SideInfo(document_id=b.document_id, company=b.company, year=b.year),
        bottom_line=bottom, areas=areas, tally=tally,
        a_notes=_notes(analysis.company_a if analysis else None),
        b_notes=_notes(analysis.company_b if analysis else None),
        ai=analysis is not None, notice=notice,
    )


def analyse(a: Side, b: Side) -> HeadToHead:
    """Score in code, then ask the model to explain. Never raises for a model failure."""
    scored = score(a, b)
    try:
        return compose(a, b, scored, explain(a, b, scored))
    except QuotaExhaustedError:
        return compose(a, b, scored, None, "The AI daily limit is used up, so only the code-made scoreboard is shown.")
    except Exception:  # noqa: BLE001 - any model failure must not break the page
        logger.exception("head to head: the model call failed")
        return compose(a, b, scored, None, "The AI explanation is not available right now. Showing the code-made scoreboard.")
