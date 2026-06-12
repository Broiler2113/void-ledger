"""M4 — investor archetypes & emergent price discovery."""
import math

from config import Config
from sim.investor import Archetype
from sim.model import Market


def _fresh(seed: int = 0) -> Market:
    cfg = Config()
    cfg.rng_seed = seed
    return Market(cfg)


def test_seeds_500_investors_with_all_six_archetypes():
    m = _fresh()
    assert len(m.investors) == 500
    archs = {inv.archetype for inv in m.investors.values()}
    assert archs == set(Archetype)


def test_initial_share_distribution_is_conserved():
    """The sum of investor holdings of a stock must equal the company's
    shares_outstanding — no shares minted or destroyed at bootstrap."""
    m = _fresh()
    for co in m.companies.values():
        held = sum(inv.holdings.get(co.id, 0.0) for inv in m.investors.values())
        assert math.isclose(held, co.shares_outstanding, rel_tol=1e-9)


def test_one_tick_generates_trades_and_moves_prices():
    m = _fresh()
    initial_prices = {c.id: c.stock_price for c in m.companies.values()}
    m.step()
    n_trades = len(m.exchange._trade_log)
    assert n_trades > 0
    # at least some stocks should have moved (not all stuck)
    moved = sum(1 for c in m.companies.values()
                if c.stock_price != initial_prices[c.id])
    assert moved > 0


def test_price_only_changes_from_actual_trades():
    """If no trades happen on an instrument, its stock_price stays put."""
    m = _fresh()
    # disable every investor's trade() by zeroing their cash and holdings
    for inv in m.investors.values():
        inv.cash = 0.0
        inv.holdings = {}
    initial = {c.id: c.stock_price for c in m.companies.values()}
    m.step()
    assert len(m.exchange._trade_log) == 0
    for c in m.companies.values():
        assert c.stock_price == initial[c.id]


def test_total_investor_cash_plus_share_value_is_finite_after_a_year():
    """Sanity: nobody's account explodes into NaN over a full year of
    real trading with all six archetypes."""
    m = _fresh()
    for _ in range(m.cfg.clock.days_per_year):
        m.step()
    mark = {cid: c.stock_price for cid, c in m.companies.items()}
    for inv in m.investors.values():
        nw = inv.net_worth(mark)
        assert math.isfinite(nw)


def test_winners_and_losers_emerge_after_a_year():
    """Capital follows winners: net worth distribution should widen."""
    m = _fresh()
    mark0 = {cid: c.stock_price for cid, c in m.companies.items()}
    nw0 = [inv.net_worth(mark0) for inv in m.investors.values()]
    for _ in range(m.cfg.clock.days_per_year):
        m.step()
    mark1 = {cid: c.stock_price for cid, c in m.companies.items()}
    nw1 = [inv.net_worth(mark1) for inv in m.investors.values()]
    # variance of log net worth should be larger after a year of trading
    import statistics
    def logvar(xs):
        positive = [math.log(x) for x in xs if x > 0]
        return statistics.pvariance(positive) if len(positive) > 1 else 0.0
    assert logvar(nw1) > logvar(nw0)


def test_books_clear_between_days():
    """Good-for-day model: every book has empty bids/asks after match_all."""
    m = _fresh()
    m.step()
    for book in m.exchange.books.values():
        assert book.bids == []
        assert book.asks == []
