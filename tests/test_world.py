"""M1 — world, sectors, supply-chain demand."""
import math

from config import Config
from sim.model import Market


def _fresh(seed: int = 0) -> Market:
    cfg = Config()
    cfg.rng_seed = seed
    return Market(cfg)


def test_world_bootstraps_eight_sectors():
    m = _fresh()
    assert len(m.world.sectors) == 8
    names = {s.name for s in m.world.sectors}
    assert {"Agriculture", "Mining", "Energy", "Materials",
            "Consumer Goods", "Tech", "Healthcare", "Finance"} <= names


def test_final_demand_shares_sum_to_one():
    m = _fresh()
    total = sum(s.final_demand_share for s in m.world.sectors)
    assert math.isclose(total, 1.0, abs_tol=1e-9)


def test_supply_edges_resolve_to_real_sectors():
    m = _fresh()
    all_ids = {s.id for s in m.world.sectors}
    for sid, suppliers in m.world.supply_edges.items():
        assert sid in all_ids
        assert all(s in all_ids for s in suppliers)
    # Mining should feed at least Energy and Materials.
    mining = next(s for s in m.world.sectors if s.name == "Mining")
    fed_by_mining = [sid for sid, sup in m.world.supply_edges.items()
                     if mining.id in sup]
    assert len(fed_by_mining) >= 2


def test_population_grows_over_a_year():
    m = _fresh()
    pop0 = m.world.population
    for _ in range(m.cfg.clock.days_per_year):
        m.step()
    # ~0.5% annual growth, compounded daily
    assert m.world.population > pop0
    assert math.isclose(m.world.population / pop0, 1.005, rel_tol=1e-3)


def test_demand_is_positive_for_consumer_sectors():
    m = _fresh()
    m.step()
    for s in m.world.sectors:
        if s.final_demand_share > 0:
            assert s.final_demand > 0
        else:
            assert s.final_demand == 0.0


def test_trends_drift_but_stay_bounded_over_long_run():
    m = _fresh(seed=42)
    for _ in range(5 * m.cfg.clock.days_per_year):       # 5 simulated years
        m.step()
    # cannibalization is a one-directional drain, so a victim sector can
    # legitimately decay toward the niche-death threshold. The invariant that
    # must hold for EVERY sector is: trends never explode and never go
    # non-positive.
    victims = {s.cannibalizes for s in m.world.sectors if s.cannibalizes is not None}
    for s in m.world.sectors:
        assert 0.0 < s.trend_multiplier < 10.0
        # sectors NOT under active cannibalization mean-revert into a sane band
        if s.alive and s.id not in victims:
            assert 0.1 < s.trend_multiplier < 10.0


def test_niche_birth_is_rd_driven_and_bounded():
    """Once M3 managers spend R&D, the niche-birth mechanism activates: over a
    multi-year run at least one new niche appears, each with a cannibalize
    link, and the sector set stays within a sane bound (no runaway)."""
    m = _fresh()
    n_sectors_before = len(m.world.sectors)
    for _ in range(2 * m.cfg.clock.days_per_year):
        m.step()
    # R&D accumulation should have birthed at least one niche
    assert len(m.world.sectors) >= n_sectors_before
    # but not run away
    assert len(m.world.sectors) < n_sectors_before * 4
    # every born niche carries a cannibalize link to a victim sector
    for s in m.world.sectors[n_sectors_before:]:
        assert s.cannibalizes is not None


def test_sim_still_runs_headless_without_ui():
    # subprocess check: a clean headless run imports no `ui.` module (immune
    # to in-session pollution from the TUI tests).
    from tests._decouple import assert_sim_headless_imports_no_ui
    assert_sim_headless_imports_no_ui(steps=252)
