"""M7 — macro measurement + reactive Taylor-rule central bank."""
import math

import pytest

from config import Config
from sim.macro import CentralBank, CyclePhase, MacroState
from sim.model import Market


def _fresh(seed: int = 0) -> Market:
    cfg = Config()
    cfg.rng_seed = seed
    return Market(cfg)


# ----------------------------------------------------------- Taylor rule

def test_taylor_target_hikes_on_high_inflation():
    m = _fresh()
    cb = CentralBank()
    m.macro.inflation = 0.10          # well above 2% target
    m.macro.output_gap = 0.0
    target = cb.taylor_target(m)
    # neutral(0.01) + 0.10 + 1.5*(0.10-0.02) + 0.5*0 = 0.23 → clamped to rate_max
    assert target == pytest.approx(m.cfg.macro.rate_max)


def test_taylor_target_cuts_on_slack_and_low_inflation():
    m = _fresh()
    cb = CentralBank()
    m.macro.inflation = -0.01         # deflation
    m.macro.output_gap = -0.05        # recession
    target = cb.taylor_target(m)
    # rule prescribes a negative rate → clamped to the zero lower bound
    assert target == pytest.approx(m.cfg.macro.rate_min)


def test_taylor_target_responds_monotonically_to_gap():
    m = _fresh()
    cb = CentralBank()
    m.macro.inflation = 0.02
    m.macro.output_gap = -0.02
    lo = cb.taylor_target(m)
    m.macro.output_gap = 0.02
    hi = cb.taylor_target(m)
    assert hi > lo


def test_rate_target_is_always_clamped():
    m = _fresh()
    cb = CentralBank()
    for infl, gap in [(0.5, 0.5), (-0.5, -0.5), (0.02, 0.0)]:
        m.macro.inflation = infl
        m.macro.output_gap = gap
        t = cb.taylor_target(m)
        assert m.cfg.macro.rate_min <= t <= m.cfg.macro.rate_max


# ----------------------------------------------------------- cadence + smoothing

def test_bank_only_acts_on_review_cadence():
    m = _fresh()
    cb = CentralBank()
    m.macro.inflation = 0.10           # would push rate up if reviewed
    before = m.macro.rate
    # a non-cadence day → no change
    m.clock.calendar.day = m.cfg.macro.cb_cadence_days + 1
    cb.step(m)
    assert m.macro.rate == before


def test_partial_adjustment_moves_only_part_way():
    m = _fresh()
    cb = CentralBank()
    m.macro.rate = 0.03
    m.macro.inflation = 0.10
    m.macro.output_gap = 0.0
    m.clock.calendar.day = m.cfg.macro.cb_cadence_days   # a review day
    target = cb.taylor_target(m)
    cb.step(m)
    s = m.cfg.macro.rate_smoothing
    assert m.macro.rate == pytest.approx((1 - s) * 0.03 + s * target)


# ----------------------------------------------------------- feedback into firms

def test_higher_policy_rate_raises_corporate_interest():
    m = _fresh()
    co = next(iter(m.companies.values()))
    co.books.real.balance.debt = 10_000_000.0
    # low-rate world
    m.macro.rate = 0.01
    co.books.real.income.interest = 0.0
    co.produce(m)
    low = co.books.real.income.interest
    # high-rate world, same debt
    co.books.real.income.interest = 0.0
    m.macro.rate = 0.15
    co.produce(m)
    high = co.books.real.income.interest
    assert high > low


# ----------------------------------------------------------- measurement

def test_inflation_rises_when_consumer_prices_climb():
    m = _fresh()
    # ratchet every consumer sector's price up over a year of observations
    for _ in range(m.cfg.clock.days_per_year):
        for s in m.world.sectors:
            if s.final_demand_share > 0:
                s.avg_unit_price *= 1.001     # ~+0.1%/day
        m.world._recompute_final_demand()
        m.macro.observe(m)
    assert m.macro.inflation > 0.05


def test_price_index_anchored_to_one_at_bootstrap():
    m = _fresh()
    assert m.macro.price_index == pytest.approx(1.0)
    assert m.macro.potential_gdp > 0


# ----------------------------------------------------------- live integration

def test_macro_state_stays_finite_and_bounded_over_a_run():
    m = _fresh()
    for _ in range(2 * m.cfg.clock.days_per_year):
        m.step()
    assert math.isfinite(m.macro.rate)
    assert m.cfg.macro.rate_min <= m.macro.rate <= m.cfg.macro.rate_max
    assert math.isfinite(m.macro.inflation)
    assert math.isfinite(m.macro.output_gap)
    assert m.macro.phase in set(CyclePhase)
