"""VOID LEDGER VL-M1 — universe generator + faction war logic.

These guard the structural invariants the rest of the game leans on:
seed-determinism (a fresh game must reproduce exactly from its seed), route
graph connectivity (you can always reach every station), station/faction
counts, and the war loop's conservation properties (no station vanishes; a
captured station has exactly one owner).
"""
import random

from config import VOID_DEFAULT
from sim.faction import (Faction, RepTier, evaluate_wars, recompute_strength,
                         rep_tier)
from sim.route import Route, RouteGraph
from world.generator import generate_universe


# --------------------------------------------------------------- structure
def test_counts_within_spec():
    uni = generate_universe(VOID_DEFAULT, seed=1)
    assert len(uni.stations) == VOID_DEFAULT.universe.n_stations
    assert len(uni.stations) >= 200
    assert (VOID_DEFAULT.universe.n_factions_min
            <= len(uni.factions)
            <= VOID_DEFAULT.universe.n_factions_max)


def test_every_station_owned_by_exactly_one_faction():
    uni = generate_universe(VOID_DEFAULT, seed=7)
    owned = [sid for f in uni.factions.values() for sid in f.controlled_stations]
    assert sorted(owned) == sorted(uni.stations)          # partition, no dups
    assert len(owned) == len(set(owned))


def test_graph_is_connected():
    for seed in range(5):
        uni = generate_universe(VOID_DEFAULT, seed=seed)
        assert uni.graph.is_connected(), f"seed {seed} produced a split graph"
        assert min(uni.graph.degree(s) for s in uni.stations) >= 1


def test_route_attributes_are_valid():
    uni = generate_universe(VOID_DEFAULT, seed=3)
    for r in uni.graph.routes:
        assert r.fuel_cost > 0
        assert r.distance_ticks >= VOID_DEFAULT.universe.min_ticks
        assert 0.0 <= r.hazard_level <= 1.0
        assert (r.express_fee > 0) == r.has_express_lane


def test_station_services_match_type():
    uni = generate_universe(VOID_DEFAULT, seed=2)
    # black_market service appears only on black_market stations
    for s in uni.stations.values():
        if s.has("black_market"):
            assert s.type == "black_market"


# --------------------------------------------------------------- determinism
def test_same_seed_reproduces_identical_universe():
    a = generate_universe(VOID_DEFAULT, seed=42)
    b = generate_universe(VOID_DEFAULT, seed=42)
    # compare structural fields directly (Universe has no routes_list helper)
    assert [s.__dict__ for s in a.stations.values()] == \
           [s.__dict__ for s in b.stations.values()]
    assert [(f.id, f.name, sorted(f.controlled_stations))
            for f in a.factions.values()] == \
           [(f.id, f.name, sorted(f.controlled_stations))
            for f in b.factions.values()]
    assert [(r.a, r.b, r.fuel_cost, r.distance_ticks, r.hazard_level)
            for r in a.graph.routes] == \
           [(r.a, r.b, r.fuel_cost, r.distance_ticks, r.hazard_level)
            for r in b.graph.routes]


def test_different_seeds_differ():
    a = generate_universe(VOID_DEFAULT, seed=1)
    b = generate_universe(VOID_DEFAULT, seed=2)
    names_a = [s.name for s in a.stations.values()]
    names_b = [s.name for s in b.stations.values()]
    assert names_a != names_b


# --------------------------------------------------------------- routing
def test_shortest_path_reaches_everywhere():
    uni = generate_universe(VOID_DEFAULT, seed=5)
    src = uni.start_station_id
    for dst in list(uni.stations)[::25]:
        path, cost = uni.graph.shortest_path(src, dst, by="ticks")
        assert path and path[0] == src and path[-1] == dst
        assert cost >= 0


def test_express_never_increases_tick_cost():
    g = RouteGraph()
    g.add_route(Route(a=0, b=1, fuel_cost=10.0, distance_ticks=10,
                      hazard_level=0.1, has_express_lane=True, express_fee=5.0))
    _, slow = g.shortest_path(0, 1, by="ticks", use_express=False)
    _, fast = g.shortest_path(0, 1, by="ticks", use_express=True)
    assert fast <= slow


# --------------------------------------------------------------- war logic
def test_war_conserves_stations():
    uni = generate_universe(VOID_DEFAULT, seed=9)
    total_before = sum(len(f.controlled_stations) for f in uni.factions.values())
    rng = random.Random(123)
    for _ in range(60):
        evaluate_wars(uni.factions, uni.graph, VOID_DEFAULT.faction, rng)
    # no station is owned twice; total never changes
    owned = [sid for f in uni.factions.values() for sid in f.controlled_stations]
    assert len(owned) == len(set(owned))
    assert sum(len(f.controlled_stations) for f in uni.factions.values()) == total_before


def test_war_is_deterministic_under_fixed_rng():
    def run():
        uni = generate_universe(VOID_DEFAULT, seed=11)
        rng = random.Random(999)
        ev = []
        for _ in range(50):
            evaluate_wars(uni.factions, uni.graph, VOID_DEFAULT.faction, rng,
                          on_event=lambda k, **kw: ev.append((k, tuple(sorted(kw.items())))))
        terr = {f.id: sorted(f.controlled_stations) for f in uni.factions.values()}
        return ev, terr
    assert run() == run()


def test_rep_tier_thresholds():
    fc = VOID_DEFAULT.faction
    assert rep_tier(-500, fc) is RepTier.LOCKED
    assert rep_tier(-100, fc) is RepTier.HOSTILE
    assert rep_tier(100, fc) is RepTier.NEUTRAL
    assert rep_tier(500, fc) is RepTier.FRIENDLY
    assert rep_tier(900, fc) is RepTier.ALLIED


def test_recompute_strength_uses_territory_and_caps():
    fc = VOID_DEFAULT.faction
    f = Faction(id=0, name="X", color="#fff", archetype="syndicate",
                personality={}, controlled_stations={1, 2, 3})
    recompute_strength(f, fc, company_cap_total=0.0)
    base = f.military_strength
    recompute_strength(f, fc, company_cap_total=1.0e9)
    assert f.military_strength > base       # company cap adds strength
