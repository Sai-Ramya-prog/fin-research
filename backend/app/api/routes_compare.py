"""
app/api/routes_compare.py
───────────────────────────────────────────────────────────────────────────────
Head to head. Mounted under /compare.

  POST /compare/head-to-head   body {document_a, document_b, regenerate?}

Two different companies, both already analysed. The winner of each area is decided
in code (app.headtohead); the model only explains. The result is saved per pair and
is reused until either report's numbers or flags change.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session as DBSession

from app import headtohead as h2h
from app.company import normalize_company
from app.config import settings
from app.db.engine import get_session, session_scope
from app.db.models import Comparison, Document

logger = logging.getLogger(__name__)
router = APIRouter()


def _db():
    yield from get_session()


class HeadToHeadIn(BaseModel):
    document_a: uuid.UUID
    document_b: uuid.UUID
    regenerate: bool = False


def _document(db: DBSession, doc_id: uuid.UUID) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Document {doc_id} not found")
    if doc.extraction_status != "done":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{doc.company or doc.filename} has not been analysed yet. Wait for its Extract badge to turn green.")
    return doc


def _saved(a: uuid.UUID, b: uuid.UUID, fingerprint: str) -> h2h.HeadToHead | None:
    """The saved analysis for this pair, if it is still fresh. A cache problem is never fatal."""
    try:
        with session_scope() as db:
            row = db.query(Comparison).filter(Comparison.document_a_id == a, Comparison.document_b_id == b).first()
            if row is None or row.facts_hash != fingerprint:
                return None
            result = h2h.HeadToHead.model_validate(row.result)
            result.cached = True
            return result
    except Exception:  # noqa: BLE001
        logger.warning("head to head: could not read the saved result", exc_info=True)
        return None


def _save(a: uuid.UUID, b: uuid.UUID, fingerprint: str, result: h2h.HeadToHead) -> None:
    try:
        with session_scope() as db:
            payload = result.model_copy(update={"cached": False}).model_dump(mode="json")
            row = db.query(Comparison).filter(Comparison.document_a_id == a, Comparison.document_b_id == b).first()
            if row is None:
                db.add(Comparison(document_a_id=a, document_b_id=b, facts_hash=fingerprint,
                                  result=payload, model=settings.llm_model))
            else:
                row.facts_hash, row.result, row.model = fingerprint, payload, settings.llm_model
    except Exception:  # noqa: BLE001
        logger.warning("head to head: could not save the result", exc_info=True)


@router.post("/head-to-head", response_model=h2h.HeadToHead, summary="Who is better at what, for two companies")
def head_to_head(body: HeadToHeadIn, db: DBSession = Depends(_db)) -> h2h.HeadToHead:
    if body.document_a == body.document_b:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Pick two different companies.")
    doc_a = _document(db, body.document_a)
    doc_b = _document(db, body.document_b)
    if normalize_company(doc_a.company) and normalize_company(doc_a.company) == normalize_company(doc_b.company):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Pick two different companies.")

    side_a, side_b = h2h.load_side(db, doc_a), h2h.load_side(db, doc_b)
    scored = h2h.score(side_a, side_b)
    if not any(w in ("a", "b", "even") for area, w, _ in scored if area.key != "red_flags"):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "These two reports share no verified ratios to compare.")

    fingerprint = h2h.fingerprint(h2h.facts_for_prompt(side_a, side_b, scored))
    if not body.regenerate:
        saved = _saved(doc_a.id, doc_b.id, fingerprint)
        if saved is not None:
            return saved

    result = h2h.analyse(side_a, side_b)
    result.model = settings.llm_model if result.ai else None
    if result.ai:                       # a code-only fallback is never saved
        _save(doc_a.id, doc_b.id, fingerprint, result)
    return result
