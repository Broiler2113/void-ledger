"""M9 — news feed + quarterly earnings.

Every structural event in the sim (earnings, IPO, bankruptcy, rate decision,
niche birth/death, margin call) lands in the append-only EventBus with a
human-readable narration. These tests pin the earnings math and consensus
surprise, the read API the UI/player poll, and that a live run actually
populates the feed.
"""
import math

import pytest

from config import Config
from sim import earnings, instruments
from sim.events import Event, EventBus, EventKind
from sim.exchange import Order, OrderKind, Side
from sim.model import Market


def _fresh(seed: int = 0) -> Market:
    cfg = Config()
    cfg.rng_seed = seed
    return Market(cfg)


# ----------------------------------------------------------- EventBus read API

def test_flush_moves_buffer_into_permanent_log():
    bus = EventBus()
    bus.emit(Event(day=1, kind=EventKind.EARNINGS, narration="x"))
    assert bus.all_events == []          # not yet flushed
    flushed = bus.flush()
    assert len(flushed) == 1
    assert len(bus.all_events) == 1
    assert bus.flush() == []             # buffer drained


def test_recent_and_by_kind_filter():
    bus = EventBus()
    for i in range(5):
        bus.emit(Event(day=i, kind=EventKind.EARNINGS, narration=f"e{i}"))
    bus.emit(Event(day=9, kind=EventKind.IPO, narration="ipo"))
    bus.flush()
    assert len(bus.recent(3)) == 3
    assert bus.recent(3)[-1].kind == EventKind.IPO
    assert len(bus.by_kind(EventKind.EARNINGS)) == 5
    assert len(bus.recent(10, kind=EventKind.EARNINGS)) == 5


def test_headlines_skip_empty_narration():
    bus = EventBus()
    bus.emit(Event(day=1, kind=EventKind.TRADE, narration=""))
    bus.emit(Event(day=2, kind=EventKind.IPO, narration="ACME IPOs"))
    bus.flush()
    lines = bus.headlines()
    assert len(lines) == 1
    assert "ACME IPOs" in lines[0]


# ----------------------------------------------------------- earnings math

def test_consensus_is_none_then_trailing_mean():
    assert earnings._consensus_eps([]) is None
    assert earnings._consensus_eps([1.0]) == pytest.approx(1.0)
    assert earnings._consensus_eps([1.0, 2.0, 3.0]) == pytest.approx(2.0)
    # only the last four prints count
    assert earnings._consensus_eps([10.0, 1.0, 1.0, 1.0, 1.0]) == pytest.approx(1.0)


def test_report_quarter_emits_one_event_per_public_company():
    m = _fresh()
    n_public = sum(1 for c in m.companies.values()
                   if c.is_public and c.lifecycle.value != "dead")
    earnings.report_quarter(m)
    events = m.events.flush()
    earnings_events = [e for e in events if e.kind == EventKind.EARNINGS]
    assert len(earnings_events) == n_public
    # first report has no consensus → expected_eps None, surprise 0
    e = earnings_events[0]
    assert e.payload["expected_eps"] is None
    assert e.payload["surprise"] == 0.0
    assert "first report" in e.narration


def test_eps_surprise_is_relative_to_prior_consensus():
    m = _fresh()
    co = next(c for c in m.companies.values() if c.is_public)
    mgr = m.managers[co.manager_id]
    # seed a consensus of $1.00 EPS
    mgr.eps_history = [1.0, 1.0]
    # engineer this quarter's books so net income / shares = $2.00 EPS
    inc = co.books.real.income
    inc.revenue = 2.0 * co.shares_outstanding
    inc.cogs = inc.opex = inc.interest = 0.0
    earnings.report_quarter(m)
    e = next(ev for ev in m.events.flush()
             if ev.kind == EventKind.EARNINGS and ev.payload["company_id"] == co.id)
    assert e.payload["eps"] == pytest.approx(2.0)
    assert e.payload["expected_eps"] == pytest.approx(1.0)
    assert e.payload["surprise"] == pytest.approx(1.0)      # +100%
    assert "beat" in e.narration
    # the surprise is published on the company as a signal
    assert co.last_earnings_surprise == pytest.approx(1.0)


def test_eps_history_records_and_is_capped():
    m = _fresh()
    co = next(c for c in m.companies.values() if c.is_public)
    mgr = m.managers[co.manager_id]
    for _ in range(12):
        earnings.report_quarter(m)
        m.events.flush()
    assert len(mgr.eps_history) == 8        # capped at 8 prints


def test_dead_and_private_firms_do_not_report():
    m = _fresh()
    from sim.company import Lifecycle
    pubs = [c for c in m.companies.values() if c.is_public]
    pubs[0].lifecycle = Lifecycle.DEAD
    pubs[1].is_public = False
    earnings.report_quarter(m)
    reported = {e.payload["company_id"]
                for e in m.events.flush() if e.kind == EventKind.EARNINGS}
    assert pubs[0].id not in reported
    assert pubs[1].id not in reported


# ----------------------------------------------------------- event wiring

def test_rate_decision_event_on_a_move():
    m = _fresh()
    m.macro.inflation = 0.12               # push the Taylor target up hard
    m.macro.output_gap = 0.02
    m.clock.calendar.day = m.cfg.macro.cb_cadence_days    # a review day
    m.central_bank.step(m)
    evs = [e for e in m.events.flush() if e.kind == EventKind.RATE_DECISION]
    assert len(evs) == 1
    assert evs[0].payload["new_rate"] > evs[0].payload["old_rate"]
    assert "hikes" in evs[0].narration


def test_no_rate_event_when_rate_unchanged():
    m = _fresh()
    # park inflation/gap so the Taylor target equals the current rate → no move
    m.macro.rate = m.central_bank.taylor_target(m)
    m.clock.calendar.day = m.cfg.macro.cb_cadence_days
    m.central_bank.step(m)
    assert [e for e in m.events.flush() if e.kind == EventKind.RATE_DECISION] == []


def test_margin_call_event_names_the_player():
    m = _fresh()
    p = m.attach_player(starting_capital=10_000.0)
    cid, co = next(iter(m.companies.items()))
    price = co.stock_price
    p.account.holdings[cid] = -5000.0
    p.account.cash = 10_000.0 + 5000.0 * price
    # liquidity for the forced buy-to-cover
    book = m.exchange.book_for(cid)
    book._insert_limit(Order(id=m.new_id(), account_id=next(iter(m.investors)),
                             instrument_id=cid, side=Side.SELL, kind=OrderKind.LIMIT,
                             qty=10_000.0, price=price * 1.5, ts=0))
    instruments.run_cascade(m)
    calls = [e for e in m.events.flush() if e.kind == EventKind.MARGIN_CALL]
    assert calls
    assert any(c.payload["is_player"] for c in calls)
    assert "the player" in calls[0].narration


# ----------------------------------------------------------- live integration

def test_live_run_populates_the_feed_with_earnings():
    m = _fresh()
    for _ in range(2 * m.cfg.clock.days_per_year):    # two years → ~8 quarters
        m.step()
    events = m.events.all_events
    assert events, "a two-year run should generate news"
    kinds = {e.kind for e in events}
    assert EventKind.EARNINGS in kinds
    # every earnings headline is non-empty and finite
    for e in m.events.by_kind(EventKind.EARNINGS):
        assert e.narration
        assert math.isfinite(e.payload["eps"])
    # the read API never mutates the log
    before = len(m.events.all_events)
    _ = m.events.recent(10)
    _ = m.events.headlines(10)
    assert len(m.events.all_events) == before
