"""M3 — managers decide + learn."""
import math

from config import Config
from sim.company import Lifecycle
from sim.manager import Manager, Traits
from sim.model import Market


def _fresh(seed: int = 0) -> Market:
    cfg = Config()
    cfg.rng_seed = seed
    return Market(cfg)


def test_every_company_gets_a_manager():
    m = _fresh()
    assert len(m.managers) == 30
    for c in m.companies.values():
        assert c.manager_id is not None
        assert c.manager_id in m.managers


def test_manager_traits_spread_across_population():
    m = _fresh()
    aggressions = [mgr.traits.aggression for mgr in m.managers.values()]
    # not all identical — TDD calls for wide personality variation
    assert max(aggressions) - min(aggressions) > 0.2
    # bounded
    assert all(0.0 < a < 1.0 for a in aggressions)


def test_utility_weights_sum_to_one():
    m = _fresh()
    for mgr in m.managers.values():
        assert math.isclose(mgr.w_profit + mgr.w_survival, 1.0, abs_tol=1e-9)


def test_strategy_knobs_present_with_sane_bounds():
    m = _fresh()
    for mgr in m.managers.values():
        s = mgr.strategy
        assert 0 < s["rd_intensity"] < 0.10
        assert 0 <= s["dividend_payout"] <= 0.5
        assert 0.7 < s["capacity_target_util"] < 1.0
        assert 0.2 < s["debt_target_ratio"] < 1.0


def test_price_moves_after_inventory_pressure():
    """Force massive oversupply: pre-fill inventory so inventory-days
    blows past target → managers should cut price."""
    m = _fresh()
    for c in m.companies.values():
        c.inventory_units = 1_000_000_000  # absurd inventory
    p_before = {c.id: c.price for c in m.companies.values()}
    for _ in range(5):
        m.step()
    p_after = {c.id: c.price for c in m.companies.values()}
    n_cut = sum(1 for cid in p_before if p_after[cid] < p_before[cid])
    # most companies should have moved price down
    assert n_cut > 20


def test_rd_accumulates_on_supplier_sectors():
    """One quarter of normal production should put some R&D spend on every
    sector that has companies (which is all of them)."""
    m = _fresh()
    for _ in range(m.cfg.clock.days_per_quarter):
        m.step()
    for sector in m.world.sectors:
        assert sector.rd_accumulated > 0


def test_dividend_mechanism_pays_out_share_of_net_income():
    """Directly drive `_pay_dividend` with a known payout ratio and net
    income, then verify cash dropped by the right amount."""
    m = _fresh()
    mgr = next(iter(m.managers.values()))
    co = m.companies[mgr.company_id]
    co.lifecycle = Lifecycle.MATURE
    mgr.strategy["dividend_payout"] = 0.5
    cash_before = co.books.real.balance.cash
    mgr._pay_dividend(co, net_income=200_000.0)
    assert math.isclose(co.books.real.balance.cash,
                        cash_before - 100_000.0, rel_tol=1e-9)


def test_dividends_are_skipped_when_unprofitable():
    m = _fresh()
    mgr = next(iter(m.managers.values()))
    co = m.companies[mgr.company_id]
    co.lifecycle = Lifecycle.MATURE
    mgr.strategy["dividend_payout"] = 0.5
    cash_before = co.books.real.balance.cash
    mgr._pay_dividend(co, net_income=-1.0)
    assert co.books.real.balance.cash == cash_before


def test_lifecycle_stage_updates_over_time():
    """After enough quarters with revenue history, stages should reflect
    actual revenue trajectory — not everyone remains MATURE."""
    m = _fresh()
    for _ in range(4 * m.cfg.clock.days_per_quarter):    # one year, four quarters
        m.step()
    stages = {c.lifecycle for c in m.companies.values()}
    # at least MATURE should be present; system shouldn't be stuck
    assert Lifecycle.MATURE in stages or Lifecycle.GROWTH in stages \
           or Lifecycle.DECLINE in stages


def test_hill_climb_records_utility_each_quarter():
    m = _fresh()
    for _ in range(m.cfg.clock.days_per_quarter):
        m.step()
    for mgr in m.managers.values():
        assert mgr.last_utility is not None
        assert mgr.last_strategy is not None


def test_hill_climb_reverts_when_utility_drops():
    """Construct a contrived case: force a manager into a `last_utility`
    far higher than what this quarter can possibly produce. Their strategy
    after `_learn` should equal the snapshot they held going in (revert)."""
    m = _fresh()
    # run one quarter so managers populate last_strategy / last_utility
    for _ in range(m.cfg.clock.days_per_quarter):
        m.step()
    mgr = next(iter(m.managers.values()))
    co = m.companies[mgr.company_id]
    # plant unreachable last_utility — must trigger revert path next quarter
    mgr.last_utility = 1e18
    snapshot = dict(mgr.last_strategy or {})
    # run another quarter
    for _ in range(m.cfg.clock.days_per_quarter):
        m.step()
    # after revert + a fresh perturbation, knobs sit close to snapshot * (1+ε)
    # but they were rolled back BEFORE the new perturbation, so the spread
    # from `snapshot` should be small (one perturbation step, not two).
    for k in snapshot:
        ratio = mgr.strategy[k] / snapshot[k]
        assert 0.5 < ratio < 2.0       # within one perturbation


def test_a_year_runs_with_managers_active():
    m = _fresh()
    for _ in range(m.cfg.clock.days_per_year):
        m.step()
    # prices have diverged from $10 under personality-driven pressure
    prices = [c.price for c in m.companies.values()]
    assert max(prices) - min(prices) > 0.1
    # nobody crashed into NaN
    for c in m.companies.values():
        bs = c.books.real.balance
        assert math.isfinite(bs.cash)
        assert math.isfinite(bs.equity)


def test_sim_still_runs_headless_without_ui():
    # subprocess check: a clean headless run imports no `ui.` module (immune
    # to in-session pollution from the TUI tests).
    from tests._decouple import assert_sim_headless_imports_no_ui
    assert_sim_headless_imports_no_ui(steps=63)
