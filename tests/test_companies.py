"""M2 — companies, production, market clearing, books accumulation."""
import math

from config import Config
from sim.company import Lifecycle
from sim.model import Market


def _fresh(seed: int = 0) -> Market:
    cfg = Config()
    cfg.rng_seed = seed
    return Market(cfg)


def test_seeds_thirty_companies_across_eight_sectors():
    m = _fresh()
    assert len(m.companies) == 30
    by_sector: dict[int, int] = {}
    for c in m.companies.values():
        by_sector[c.primary_sector] = by_sector.get(c.primary_sector, 0) + 1
    # All 8 sectors get at least one company.
    assert set(by_sector.keys()) == {s.id for s in m.world.sectors}
    assert all(n >= 2 for n in by_sector.values())


def test_starting_balance_sheets_are_solvent():
    m = _fresh()
    for c in m.companies.values():
        bs = c.books.real.balance
        assert bs.cash > 0
        assert bs.ppe > 0
        assert bs.equity > 0
        assert c.shares_outstanding > 0
        # stock_price seeded to book value per share so M4 has an anchor
        assert math.isclose(c.stock_price,
                            bs.equity / c.shares_outstanding,
                            rel_tol=1e-9)


def test_one_tick_books_cogs_and_opex_for_everyone():
    m = _fresh()
    m.step()
    for c in m.companies.values():
        # Inventory may be 0 if demand exceeded supply (e.g. Mining at start
        # gets cleaned out by Energy+Materials intermediate demand). What
        # must hold is that production happened — books reflect COGS + opex.
        assert c.books.real.income.cogs > 0
        assert c.books.real.income.opex > 0
        assert c.inventory_units >= 0
        assert c.inventory_value >= 0


def test_one_tick_creates_intermediate_demand_on_supplier_sectors():
    """Downstream companies producing should push intermediate demand
    onto their supplier sectors. Mining (raw, no consumer share) must show
    intermediate demand > 0 because Energy/Materials companies bought from it."""
    m = _fresh()
    m.step()
    mining = next(s for s in m.world.sectors if s.name == "Mining")
    materials = next(s for s in m.world.sectors if s.name == "Materials")
    assert mining.intermediate_demand > 0
    assert materials.intermediate_demand > 0
    # Finance has no inputs and is consumer-only — no intermediate demand on it.
    finance = next(s for s in m.world.sectors if s.name == "Finance")
    assert finance.intermediate_demand == 0


def test_revenue_arrives_for_consumer_facing_companies():
    m = _fresh()
    m.step()
    consumer = [c for c in m.companies.values()
                if m.world.sector(c.primary_sector).name == "Consumer Goods"]
    assert consumer
    for c in consumer:
        assert c.books.real.income.revenue > 0
        # market share should be > 0 and < 1 (multiple competitors)
        share = c.market_share[c.primary_sector]
        assert 0 < share < 1


def test_market_shares_sum_to_one_per_sector():
    m = _fresh()
    m.step()
    for sector in m.world.sectors:
        cos = [c for c in m.companies.values()
               if c.primary_sector == sector.id]
        if not cos:
            continue
        total = sum(c.market_share.get(sector.id, 0) for c in cos)
        assert math.isclose(total, 1.0, abs_tol=1e-9)


def test_quarter_close_resets_income_statement():
    m = _fresh()
    # tick to one day before quarter end so the next tick fires close_quarter
    for _ in range(m.cfg.clock.days_per_quarter - 1):
        m.step()
    sample = next(iter(m.companies.values()))
    inc_before = sample.books.real.income
    assert inc_before.revenue > 0  # accumulated through the quarter
    m.step()                       # this is the quarter-end tick
    assert sample.books.real.income.revenue == 0
    assert sample.books.real.income.cogs == 0


def test_supplier_avg_price_is_capacity_weighted():
    m = _fresh()
    # all companies start at the same price, so avg should equal that price
    for sector in m.world.sectors:
        cos = [c for c in m.companies.values()
               if c.primary_sector == sector.id]
        if cos:
            assert math.isclose(sector.avg_unit_price,
                                cos[0].price, rel_tol=1e-9)


def test_books_remain_in_v1_alias_mode():
    """Reported books should still alias real books in v1 — no fraud yet."""
    m = _fresh()
    for c in m.companies.values():
        assert not c.books.is_fraudulent
        assert c.books.reported is c.books.real


def test_a_year_of_ticks_doesnt_explode():
    """End-to-end smoke: a full simulated year with all 30 companies
    producing, clearing, and closing books each quarter."""
    m = _fresh()
    for _ in range(m.cfg.clock.days_per_year):
        m.step()
    # nobody has imploded into NaN territory
    for c in m.companies.values():
        bs = c.books.real.balance
        assert math.isfinite(bs.cash)
        assert math.isfinite(bs.equity)
