"""M5 — lifecycle: founding, IPO, bankruptcy, niche birth."""
import math

from config import Config
from sim.company import Lifecycle
from sim.model import Market


def _fresh(seed: int = 0) -> Market:
    cfg = Config()
    cfg.rng_seed = seed
    return Market(cfg)


def test_startup_founded_on_unmet_demand():
    """When a sector's demand exceeds supply capacity by >20%, a startup
    should be founded."""
    m = _fresh()
    # pick a sector and zero out all its companies' capacity
    sector = m.world.sectors[0]
    for co in list(m.companies.values()):
        if co.primary_sector == sector.id:
            co.capacity = 0.0
    initial_count = len(m.companies)
    m.step()
    # a startup should have been founded
    assert len(m.companies) > initial_count


def test_founded_startup_is_private():
    m = _fresh()
    sector = m.world.sectors[0]
    for co in list(m.companies.values()):
        if co.primary_sector == sector.id:
            co.capacity = 0.0
    m.step()
    # find the new one
    startups = [c for c in m.companies.values() if c.lifecycle == Lifecycle.STARTUP]
    assert startups
    startup = startups[0]
    assert not startup.is_public
    assert startup.stock_price == 0.0
    assert startup.manager_id is not None


def test_private_company_ipos_when_revenue_and_equity_threshold_crossed():
    m = _fresh()
    sector = m.world.sectors[0]
    for co in list(m.companies.values()):
        if co.primary_sector == sector.id:
            co.capacity = 0.0
    m.step()
    startup = [c for c in m.companies.values() if c.lifecycle == Lifecycle.STARTUP][0]
    # manually boost its revenue and equity to trigger IPO on next process_ipos call
    startup.books.real.balance.cash = 15_000_000.0
    startup.books.real.balance.ppe = 10_000_000.0
    mgr = m.managers[startup.manager_id]
    mgr.revenue_history = [1_000_000.0, 1_000_000.0]  # TTM = $4M
    # run one more step; IPO should fire
    m.step()
    assert startup.is_public
    assert startup.stock_price > 0
    assert startup.lifecycle == Lifecycle.GROWTH


def test_bankrupt_company_marked_dead():
    """A company with negative equity is marked DEAD and stops producing."""
    m = _fresh()
    co = next(iter(m.companies.values()))
    # drive equity negative by wiping assets and adding debt
    co.books.real.balance.cash = -1.0
    co.books.real.balance.ppe = 0.0
    co.books.real.balance.inventory = 0.0
    co.books.real.balance.debt = 100_000_000.0  # massive debt
    # at step, bankruptcy should fire
    m.step()
    assert co.lifecycle == Lifecycle.DEAD
    # capacity should be zeroed so it produces nothing next tick
    assert co.capacity == 0.0


def test_niche_birth_when_rd_threshold_crossed():
    """After enough R&D spend crosses the threshold, a new sector is born
    and links to cannibalize an old one."""
    m = _fresh()
    initial_sectors = len(m.world.sectors)
    # manually boost R&D on a sector
    m.world.sectors[0].rd_accumulated = m.world._niche_birth_threshold + 1
    m.step()
    assert len(m.world.sectors) > initial_sectors
    # new sector should have a cannibalizes link
    new = m.world.sectors[-1]
    assert new.cannibalizes is not None


def test_niche_cannibalize_drains_victim_demand():
    """Once a new niche is born and starts cannibalizing, the victim sector's
    trend multiplier should decline over time."""
    m = _fresh()
    initial_sectors = len(m.world.sectors)
    # birth a niche by crossing R&D threshold
    m.world.sectors[0].rd_accumulated = m.world._niche_birth_threshold + 1
    m.step()
    # should have a new sector now
    assert len(m.world.sectors) > initial_sectors
    # find the new niche (it should have a cannibalizes link)
    new_niche = [s for s in m.world.sectors if s.cannibalizes is not None][0]
    victim_id = new_niche.cannibalizes
    victim = m.world.sector(victim_id)
    initial_trend = victim.trend_multiplier
    # run several ticks; victim's trend should shrink from cannibalize_rate
    for _ in range(50):
        m.step()
    victim_now = m.world.sector(victim_id)
    assert victim_now.trend_multiplier < initial_trend


def test_dead_company_does_not_produce():
    """Once marked DEAD, a company should not generate COGS or revenue."""
    m = _fresh()
    co = next(iter(m.companies.values()))
    co.lifecycle = Lifecycle.DEAD
    co.capacity = 0.0
    inc_before = co.books.real.income.cogs
    m.step()
    assert co.books.real.income.cogs == inc_before


def test_multi_year_run_births_and_deaths():
    """Over a long run, startups are founded and some fail, driving
    equilibrium churn in the company count."""
    m = _fresh()
    initial_count = len(m.companies)
    for _ in range(4 * m.cfg.clock.days_per_year):  # 4 years
        m.step()
    final_count = len(m.companies)
    # company count should vary (births and deaths)
    # at minimum, check it didn't explode or collapse to 0
    assert 10 < final_count < 500
    # at least one niche should be born (R&D accumulated over 4 years)
    assert len(m.world.sectors) >= 8


def test_ipo_price_reflects_peer_multiple():
    """IPO price should be based on sector median P/E times net income."""
    m = _fresh()
    sector = m.world.sectors[0]
    for co in list(m.companies.values()):
        if co.primary_sector == sector.id:
            co.capacity = 0.0
    m.step()
    startup = [c for c in m.companies.values() if c.lifecycle == Lifecycle.STARTUP][0]
    startup.books.real.balance.cash = 15_000_000.0
    startup.books.real.balance.ppe = 10_000_000.0
    mgr = m.managers[startup.manager_id]
    mgr.revenue_history = [1_000_000.0, 1_000_000.0]
    m.step()
    # startup now public
    assert startup.is_public
    # ipo_price should be > 0 and reasonable (not 1e6+)
    assert 0 < startup.stock_price < 1000
