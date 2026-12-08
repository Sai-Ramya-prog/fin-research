"""
tests/test_headtohead.py
Head to head: code decides the winners, the model only explains. A fake model and
an in-memory SQLite database: no network, no API keys.
"""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import headtohead as h
from app import llm
from app.db.models import Base, Comparison, Document, Metric, RedFlag, Session
from app.embeddings import QuotaExhaustedError

NET, OPM, GROWTH, DE, CR = "net_margin_pct", "operating_margin_pct", "revenue_growth_pct", "debt_to_equity", "current_ratio"


# ── fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def scope():
        s = maker()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    monkeypatch.setattr("app.api.routes_compare.session_scope", scope)
    return SimpleNamespace(scope=scope, maker=maker)


def _doc(s, sess_id, company, metrics, flags=(), fy=2025, extracted=True):
    d = Document(id=uuid.uuid4(), session_id=sess_id, filename=f"{company}.pdf", storage_key=f"k{uuid.uuid4()}",
                 company=company, fiscal_year=fy, status="ready", page_count=9,
                 extraction_status="done" if extracted else None, red_flag_status="done" if extracted else None)
    s.add(d)
    s.flush()
    for name, value, *rest in metrics:
        s.add(Metric(document_id=d.id, name=name, value=value, year=fy, unit="%", kind="ratio",
                     status=rest[0] if rest else "verified", source_page=3))
    for sev, typ in flags:
        s.add(RedFlag(document_id=d.id, type=typ, severity=sev, title=typ, description="d"))
    return d


@pytest.fixture()
def world(env):
    with env.scope() as s:
        sess = Session(name="s")
        s.add(sess)
        s.flush()
        apple = _doc(s, sess.id, "Apple", [(NET, 26.9), (OPM, 32.0), (GROWTH, 6.4), (DE, 1.34), (CR, 0.89)],
                     flags=[("High", "high_leverage"), ("Medium", "weak_liquidity")])
        infy = _doc(s, sess.id, "Infosys", [(NET, 16.4), (GROWTH, 6.1), (DE, 0.21), (CR, 2.27)])
        infy_old = _doc(s, sess.id, "Infosys", [(NET, 15.0), (DE, 0.3)], fy=2024)
        raw = _doc(s, sess.id, "Raw", [(NET, 5.0)], extracted=False)
        lonely = _doc(s, sess.id, "Lonely", [("revenue", 100.0)])
        return SimpleNamespace(apple=apple.id, infy=infy.id, infy_old=infy_old.id, raw=raw.id, lonely=lonely.id)


class FakeModel:
    """Writes a reason for every area, and tries to tempt the code with bad extras."""

    def __init__(self):
        self.calls = 0

    def __call__(self, schema, system, user):
        self.calls += 1
        facts = json.loads(user)
        return schema(
            bottom_line="Apple earns more. Infosys is safer.",
            reasons=[{"key": a["key"], "why": f"reason for {a['key']}"} for a in facts["areas"]]
                    + [{"key": "operating_efficiency", "why": "INVENTED reason for a no-data area"}],
            company_a={"strengths": ["Strong profit", "  ", "x" * 300], "watch_outs": ["Heavy debt"] * 9},
            company_b={"strengths": ["Little debt"], "watch_outs": ["Slow profit"]},
        )


@pytest.fixture()
def client(env):
    from app.api.main import app
    from app.api.routes_compare import _db

    def override():
        s = env.maker()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[_db] = override
    with patch("app.api.main.ping_vector_store", return_value=True), \
            patch("app.api.main.check_connection", return_value=True), \
            TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _post(client, a, b, **extra):
    return client.post("/compare/head-to-head", json={"document_a": str(a), "document_b": str(b), **extra})


# ── scoring is code ───────────────────────────────────────────────────────────

class TestDecide:
    area = {a.key: a for a in h.AREAS}

    def test_higher_is_better(self):
        assert h.decide(self.area["profitability"], 26.9, 16.4) == ("a", "clear")
        assert h.decide(self.area["profitability"], 8.0, 12.0) == ("b", "clear")

    def test_lower_is_better_for_debt_and_flags(self):
        assert h.decide(self.area["debt_safety"], 1.34, 0.21) == ("b", "clear")
        assert h.decide(self.area["red_flags"], 5.0, 1.0) == ("b", "clear")

    def test_slight_lead_is_flagged(self):
        assert h.decide(self.area["sales_growth"], 6.4, 6.1) == ("a", "slight")

    def test_equal_values_are_even(self):
        assert h.decide(self.area["profitability"], 10.0, 10.0) == ("even", None)
        assert h.decide(self.area["red_flags"], 0.0, 0.0) == ("even", None)

    def test_missing_value_means_no_data(self):
        assert h.decide(self.area["operating_efficiency"], 32.0, None) == ("none", None)

    def test_negative_equity_debt_ratio_is_the_worst(self):
        assert h.decide(self.area["debt_safety"], -3.0, 2.0) == ("b", "clear")
        assert h.decide(self.area["debt_safety"], 0.5, -3.0) == ("a", "clear")


# ── the model cannot change the scoreboard ────────────────────────────────────

class TestCompose:
    def _sides(self):
        a = h.Side("1", "Apple", 2025, {x.key: None for x in h.AREAS}, [])
        b = h.Side("2", "Infosys", 2025, {x.key: None for x in h.AREAS}, [])
        a.values.update(profitability=26.9, debt_safety=1.34, operating_efficiency=32.0)
        b.values.update(profitability=16.4, debt_safety=0.21)
        return a, b

    def test_winners_and_tally_come_from_code(self):
        a, b = self._sides()
        res = h.compose(a, b, h.score(a, b), FakeModel()(h.AnalysisOut, "", json.dumps({"areas": []})))
        by = {x.key: x for x in res.areas}
        assert by["profitability"].winner == "a" and by["debt_safety"].winner == "b"
        assert (res.tally.a, res.tally.b) == (1, 1)

    def test_no_data_row_ignores_a_made_up_reason(self):
        a, b = self._sides()
        res = h.compose(a, b, h.score(a, b), FakeModel()(h.AnalysisOut, "", json.dumps({"areas": []})))
        row = next(x for x in res.areas if x.key == "operating_efficiency")
        assert row.winner == "none" and "INVENTED" not in row.why and "Infosys" in row.why

    def test_missing_reason_falls_back_to_a_code_sentence(self):
        a, b = self._sides()
        analysis = h.AnalysisOut(bottom_line="", reasons=[])
        res = h.compose(a, b, h.score(a, b), analysis)
        row = next(x for x in res.areas if x.key == "profitability")
        assert row.why == "Apple is ahead on profitability."
        assert res.bottom_line == "Apple is ahead in 1 areas and Infosys in 1."

    def test_notes_are_trimmed_and_capped(self):
        a, b = self._sides()
        res = h.compose(a, b, h.score(a, b), FakeModel()(h.AnalysisOut, "", json.dumps({"areas": []})))
        assert "" not in res.a_notes.strengths and len(res.a_notes.strengths) == 2
        assert all(len(s) <= 120 for s in res.a_notes.strengths)
        assert len(res.a_notes.watch_outs) == h.MAX_NOTES


# ── API ───────────────────────────────────────────────────────────────────────

class TestApi:
    def test_happy_path(self, client, world):
        fake = FakeModel()
        with patch.object(llm, "call_structured", side_effect=fake):
            r = _post(client, world.apple, world.infy)
        assert r.status_code == 200, r.text
        body = r.json()
        winners = {a["key"]: a["winner"] for a in body["areas"]}
        assert winners["profitability"] == "a" and winners["debt_safety"] == "b" and winners["short_term_safety"] == "b"
        assert winners["sales_growth"] == "a" and next(a for a in body["areas"] if a["key"] == "sales_growth")["lead"] == "slight"
        assert winners["operating_efficiency"] == "none"          # Infosys has no operating margin
        assert winners["red_flags"] == "b"                         # Apple has 3+2 flag points, Infosys 0
        assert body["ai"] is True and body["cached"] is False and body["a"]["company"] == "Apple"

    def test_only_verified_numbers_count(self, client, env, world):
        with env.scope() as s:
            s.add(Metric(document_id=world.infy, name=OPM, value=99.0, year=2025, unit="%", kind="ratio",
                         status="needs_review", source_page=3))
        with patch.object(llm, "call_structured", side_effect=FakeModel()):
            body = _post(client, world.apple, world.infy).json()
        assert next(a for a in body["areas"] if a["key"] == "operating_efficiency")["winner"] == "none"

    def test_second_request_is_served_from_the_saved_result(self, client, env, world):
        fake = FakeModel()
        with patch.object(llm, "call_structured", side_effect=fake):
            _post(client, world.apple, world.infy)
            again = _post(client, world.apple, world.infy).json()
        assert fake.calls == 1 and again["cached"] is True
        with env.scope() as s:
            assert s.query(Comparison).count() == 1

    def test_changed_numbers_make_the_saved_result_stale(self, client, env, world):
        fake = FakeModel()
        with patch.object(llm, "call_structured", side_effect=fake):
            _post(client, world.apple, world.infy)
            with env.scope() as s:
                s.query(Metric).filter(Metric.document_id == world.infy, Metric.name == NET).update({"value": 40.0})
            body = _post(client, world.apple, world.infy).json()
        assert fake.calls == 2 and body["cached"] is False
        assert next(a for a in body["areas"] if a["key"] == "profitability")["winner"] == "b"

    def test_regenerate_asks_the_model_again(self, client, world):
        fake = FakeModel()
        with patch.object(llm, "call_structured", side_effect=fake):
            _post(client, world.apple, world.infy)
            _post(client, world.apple, world.infy, regenerate=True)
        assert fake.calls == 2

    def test_model_failure_still_returns_the_scoreboard_and_saves_nothing(self, client, env, world):
        with patch.object(llm, "call_structured", side_effect=RuntimeError("boom")):
            r = _post(client, world.apple, world.infy)
        body = r.json()
        assert r.status_code == 200 and body["ai"] is False and body["notice"]
        assert next(a for a in body["areas"] if a["key"] == "profitability")["winner"] == "a"
        with env.scope() as s:
            assert s.query(Comparison).count() == 0

    def test_daily_quota_message(self, client, world):
        with patch.object(llm, "call_structured", side_effect=QuotaExhaustedError("daily")):
            body = _post(client, world.apple, world.infy).json()
        assert body["ai"] is False and "limit" in body["notice"]

    def test_same_document_or_same_company_is_refused(self, client, world):
        assert _post(client, world.apple, world.apple).status_code == 400
        assert _post(client, world.infy, world.infy_old).status_code == 400

    def test_unknown_and_unanalysed_documents(self, client, world):
        assert _post(client, world.apple, uuid.uuid4()).status_code == 404
        r = _post(client, world.apple, world.raw)
        assert r.status_code == 409 and "not been analysed" in r.json()["detail"]

    def test_nothing_in_common_is_refused_before_the_model(self, client, world):
        with patch.object(llm, "call_structured", side_effect=AssertionError("no model call expected")):
            r = _post(client, world.apple, world.lonely)
        assert r.status_code == 409 and "no verified ratios" in r.json()["detail"]

    def test_a_broken_saved_result_table_does_not_break_the_page(self, client, env, world, monkeypatch):
        @contextmanager
        def broken():
            raise RuntimeError("table comparisons does not exist")
            yield
        monkeypatch.setattr("app.api.routes_compare.session_scope", broken)
        with patch.object(llm, "call_structured", side_effect=FakeModel()):
            r = _post(client, world.apple, world.infy)
        assert r.status_code == 200 and r.json()["ai"] is True
