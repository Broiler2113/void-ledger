"""VOID LEDGER VL-M2 — MARKET sim integration.

Guards the coupling between the procedural universe and the live MARKET sim:
every company is bound to exactly one faction, faction military strength tracks
its bound companies' market caps, stations price commodities/fuel from the live
sim, and newly founded companies get bound as the sim runs. The MARKET sim
itself must stay byte-for-byte decoupled (no faction knowledge leaks into it).
"""
import random

from config import VOID_DEFAULT
from game.world import GameWorld, STATION_TYPE_SECTORS


def _world(seed=0, player=False):
    cfg = VOID_DEFAULT
    cfg.seed = seed
    return GameWorld.new(cfg, attach_player=player)


# --------------------------------------------------------------- binding
def test_every_company_bound_to_one_faction():
    gw = _world(seed=3)
    bound = [cid for f in gw.universe.factions.values() for cid in f.company_ids]
    assert sorted(bound) == sorted(gw.market.companies)
    assert len(bound) == len(set(bound))               # no double-binding
    for cid, c in gw.market.companies.items():
        assert c.faction_id is not None
        assert cid in gw.universe.factions[c.faction_id].company_ids


def test_binding_is_balanced_and_no_faction_starved():
    gw = _world(seed=1)
    counts = [len(f.company_ids) for f in gw.universe.factions.values()]
    assert all(n > 0 for n in counts), "a faction was left with no companies"
    assert max(counts) - min(counts) <= 1               # greedy least-loaded


def test_company_sector_matches_faction_specialty_when_possible():
    gw = _world(seed=2)
    for fid, f in gw.universe.factions.items():
        spec = gw.faction_specialty_sectors(fid)
        if not spec:
            continue
        for cid in f.company_ids:
            sec = gw.market.companies[cid].primary_sector
            # bound company's sector is in the faction specialty, unless the
            # sector is one no faction specializes in (niche fallback)
            covered_anywhere = any(
                sec in gw.faction_specialty_sectors(o)
                for o in gw.universe.factions)
            if covered_anywhere:
                assert sec in spec


# --------------------------------------------------------------- power link
def test_military_strength_tracks_company_caps():
    gw = _world(seed=4)
    fid = next(iter(gw.universe.factions))
    before = gw.universe.factions[fid].military_strength
    # crash this faction's companies to zero market cap
    for cid in gw.universe.factions[fid].company_ids:
        gw.market.companies[cid].stock_price = 0.0
    gw.refresh_military()
    after = gw.universe.factions[fid].military_strength
    assert after < before


def test_strength_has_company_component():
    gw = _world(seed=5)
    fid = max(gw.universe.factions,
              key=lambda i: gw.faction_company_cap(i))
    cap = gw.faction_company_cap(fid)
    f = gw.universe.factions[fid]
    fcfg = gw.cfg.faction
    expected = (fcfg.strength_base
                + fcfg.territory_strength * len(f.controlled_stations)
                + fcfg.mil_cap_coef * cap)
    assert abs(f.military_strength - expected) < 1e-6


# --------------------------------------------------------------- prices
def test_station_prices_come_from_sim():
    gw = _world(seed=6)
    for sid, st in gw.universe.stations.items():
        assert st.sector_id is not None
        price = gw.station_commodity_price(sid)
        fuel = gw.station_fuel_price(sid)
        assert price > 0 and fuel > 0
    # changing a sector's sim price changes the station read-out
    any_station = next(iter(gw.universe.stations))
    sid = gw.universe.stations[any_station].sector_id
    sec = gw.market.world.sector(sid)
    sec.avg_unit_price *= 2
    # a station on that sector reflects the change
    same = [s for s in gw.universe.stations
            if gw.universe.stations[s].sector_id == sid][0]
    assert gw.station_commodity_price(same) == sec.avg_unit_price


# --------------------------------------------------------------- ticking
def test_step_keeps_all_companies_bound_over_time():
    gw = _world(seed=7)
    for _ in range(120):
        gw.step()
    for cid, c in gw.market.companies.items():
        assert c.faction_id is not None
        assert cid in gw.universe.factions[c.faction_id].company_ids


def test_step_is_deterministic():
    def run():
        gw = _world(seed=8)
        for _ in range(100):
            gw.step()
        return {fid: (len(f.controlled_stations), len(f.company_ids),
                      round(f.military_strength, 3))
                for fid, f in gw.universe.factions.items()}, len(gw.events)
    assert run() == run()


# --------------------------------------------------------------- decoupling
def test_market_sim_never_learns_about_factions():
    """The sim layer must remain standalone: Company carries a nullable
    faction_id field but the MARKET tick must never set or read it."""
    from config import DEFAULT
    from sim.model import Market
    m = Market(DEFAULT)
    for _ in range(30):
        m.step()
    # a bare MARKET sim leaves every faction_id None — only the game layer binds
    assert all(c.faction_id is None for c in m.companies.values())
