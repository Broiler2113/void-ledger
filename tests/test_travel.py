"""VOID LEDGER VL-M3 — ship, travel, hazard, destruction.

The load-bearing invariant here is **tick accuracy**: a committed voyage arrives
on exactly the tick its budget hits zero, never sooner or later, and the hazard
roll fires exactly once per route. Plus the ship balance-sheet mechanics (fuel,
hull, shields, cargo) and the destruction → permadeath gate.
"""
import random

from config import VOID_DEFAULT
from game.ship import CargoLot, Component, Ship, starter_ship
from game.travel import (advance_travel, begin_travel, estimate_travel,
                         plan_multihop)
from game.world import GameWorld


def _gw(seed=0):
    cfg = VOID_DEFAULT
    cfg.seed = seed
    gw = GameWorld.new(cfg)
    gw.attach_pilot("Tester")
    return gw


class StubRng:
    """Scripted RNG: random() walks the given list (cycling); uniform()
    returns the midpoint so damage is deterministic."""
    def __init__(self, vals):
        self.vals = list(vals)
        self.i = 0

    def random(self):
        v = self.vals[self.i % len(self.vals)]
        self.i += 1
        return v

    def uniform(self, a, b):
        return (a + b) / 2.0


# ----------------------------------------------------------- ship mechanics
def test_starter_ship_state():
    s = starter_ship(VOID_DEFAULT.ship)
    assert s.hull_integrity == 100.0
    assert s.fuel_current == s.fuel_capacity
    assert s.tier("engine") == 1
    assert not s.destroyed


def test_fuel_burn_and_refuel_clamp():
    s = starter_ship(VOID_DEFAULT.ship)
    s.burn_fuel(40)
    assert s.fuel_current == 60
    added = s.refuel(999)               # cannot exceed capacity
    assert added == 40 and s.fuel_current == s.fuel_capacity


def test_hull_damage_shield_and_destruction():
    sc = VOID_DEFAULT.ship
    s = starter_ship(sc)
    s.components["shield_gen"] = Component("shield_gen", tier=2)  # 25% absorb
    dealt = s.take_hull_damage(sc, 40.0)
    assert abs(dealt - 30.0) < 1e-9     # 40 × (1 - .25)
    assert abs(s.hull_integrity - 70.0) < 1e-9
    s.take_hull_damage(sc, 1000.0)
    assert s.hull_integrity == 0.0 and s.destroyed


def test_repair_cost_and_partial_repair():
    sc = VOID_DEFAULT.ship
    s = starter_ship(sc)
    s.hull_integrity = 50.0
    assert s.repair_cost(sc) == 50.0 * sc.hull_repair_rate
    spent = s.repair(sc, 10 * sc.hull_repair_rate)   # afford 10 points
    assert abs(s.hull_integrity - 60.0) < 1e-9
    assert abs(spent - 10 * sc.hull_repair_rate) < 1e-9


def test_cargo_capacity_and_contraband():
    sc = VOID_DEFAULT.ship
    s = starter_ship(sc)
    base = s.cargo_capacity(sc)
    s.components["cargo_expander"] = Component("cargo_expander", tier=2)
    assert s.cargo_capacity(sc) == base + sc.cargo_expander_bonus[2]
    s.cargo.append(CargoLot("Tech", 10, 100, contraband=True))
    s.cargo.append(CargoLot("Food", 5, 20))
    assert s.has_contraband()
    assert s.contraband_value() == 1000
    assert s.cargo_used() == 15


# ----------------------------------------------------------- planning
def test_estimate_cost_formula():
    gw = _gw(1)
    p = gw.pilot
    src = p.current_station_id
    r = gw.universe.graph.neighbors(src)[0]
    dst = r.other(src)
    est = estimate_travel(gw, p, dst)
    assert est.ok and est.route is not None
    expected_fuel = p.ship.effective_fuel_cost(gw.cfg.ship, r.fuel_cost)
    assert abs(est.fuel_units - expected_fuel) < 1e-9
    expected_total = (est.fuel_credits + est.docking_fee + est.express_fee)
    assert abs(est.total_credits - expected_total) < 1e-6


def test_estimate_no_direct_route():
    gw = _gw(1)
    p = gw.pilot
    # a station that is definitely not a direct neighbour
    nb = {r.other(p.current_station_id)
          for r in gw.universe.graph.neighbors(p.current_station_id)}
    far = next(s for s in gw.universe.stations
              if s != p.current_station_id and s not in nb)
    est = estimate_travel(gw, p, far)
    assert not est.ok


def test_multihop_reaches_destination():
    gw = _gw(2)
    p = gw.pilot
    dst = max(gw.universe.stations)
    path, cost = plan_multihop(gw, p, dst, by="ticks")
    assert path[0] == p.current_station_id and path[-1] == dst
    assert cost >= 0


# ----------------------------------------------------------- execution
def test_begin_travel_commits_costs_and_locks():
    gw = _gw(3)
    p = gw.pilot
    src = p.current_station_id
    r = gw.universe.graph.neighbors(src)[0]
    dst = r.other(src)
    fuel0, cred0 = p.ship.fuel_current, p.credits
    est = estimate_travel(gw, p, dst)
    ok, _ = begin_travel(gw, p, dst)
    assert ok and p.in_transit
    assert abs(p.ship.fuel_current - (fuel0 - est.fuel_units)) < 1e-9
    assert abs(p.credits - (cred0 - est.docking_fee - est.express_fee)) < 1e-6
    # cannot start a second voyage while underway
    ok2, msg2 = begin_travel(gw, p, dst)
    assert not ok2 and "underway" in msg2


def test_begin_travel_refuses_without_fuel():
    gw = _gw(3)
    p = gw.pilot
    p.ship.fuel_current = 0.0
    dst = gw.universe.graph.neighbors(p.current_station_id)[0].other(
        p.current_station_id)
    ok, msg = begin_travel(gw, p, dst)
    assert not ok and "fuel" in msg


def test_travel_is_tick_accurate():
    gw = _gw(4)
    p = gw.pilot
    src = p.current_station_id
    dst = gw.universe.graph.neighbors(src)[0].other(src)
    ok, _ = begin_travel(gw, p, dst)
    assert ok
    budget = p.voyage.ticks_total
    stub = StubRng([1.0])               # 1.0 ≥ hazard×scale ⇒ no event ever
    ticks = 0
    while p.in_transit:
        advance_travel(gw, p, stub)
        ticks += 1
        assert ticks <= budget          # never overshoots
    assert ticks == budget              # arrives exactly on budget
    assert p.current_station_id == dst and not p.in_transit


def test_hazard_rolls_exactly_once():
    gw = _gw(4)
    p = gw.pilot
    # find a multi-tick route so there's room for >1 advance
    src = p.current_station_id
    route = max(gw.universe.graph.neighbors(src), key=lambda r: r.distance_ticks)
    dst = route.other(src)
    begin_travel(gw, p, dst)
    if p.voyage.ticks_total < 2:
        return                          # nothing to prove on a 1-tick hop
    stub = StubRng([0.0, 0.0])          # always "fire", pick first kind (patrol)
    hazard_events = 0
    while p.in_transit:
        for ev in advance_travel(gw, p, stub):
            if ev["kind"] != "arrival":
                hazard_events += 1
    assert hazard_events == 1           # one roll per route, not per tick


def test_voyage_is_deterministic_under_fixed_rng():
    def run():
        gw = _gw(6)
        p = gw.pilot
        dst = gw.universe.graph.neighbors(p.current_station_id)[0].other(
            p.current_station_id)
        begin_travel(gw, p, dst)
        rng = random.Random(123)
        evs = []
        while p.in_transit:
            evs += advance_travel(gw, p, rng)
        return evs, round(p.ship.hull_integrity, 3), round(p.credits, 3)
    assert run() == run()


# ----------------------------------------------------------- destruction
def test_destruction_kills_uninsured_pilot():
    gw = _gw(7)
    p = gw.pilot
    p.ship.hull_integrity = 4.0         # one debris hit ends it
    dst = gw.universe.graph.neighbors(p.current_station_id)[0].other(
        p.current_station_id)
    begin_travel(gw, p, dst)
    # random()[0] fires the event; [1]=0.7 selects 'debris'; uniform → 19 dmg
    stub = StubRng([0.0, 0.7])
    events = advance_travel(gw, p, stub)
    assert any(e["kind"] == "ship_destroyed" and e["fatal"] for e in events)
    assert not p.alive and "debris" in p.death_reason


def test_insured_pilot_survives_destruction():
    gw = _gw(7)
    p = gw.pilot
    p.ship.hull_integrity = 4.0
    # LIFE insurance — not ship insurance — is the permadeath gate (§12.4)
    from game.insurance import buy_policy, PolicyType
    buy_policy(gw, p, PolicyType.LIFE)
    dst = gw.universe.graph.neighbors(p.current_station_id)[0].other(
        p.current_station_id)
    begin_travel(gw, p, dst)
    stub = StubRng([0.0, 0.7])
    events = advance_travel(gw, p, stub)
    assert any(e["kind"] == "ship_destroyed" and not e["fatal"] for e in events)
    assert p.alive and not p.in_transit


def test_step_advances_pilot_voyage():
    gw = _gw(8)
    p = gw.pilot
    dst = gw.universe.graph.neighbors(p.current_station_id)[0].other(
        p.current_station_id)
    begin_travel(gw, p, dst)
    budget = p.voyage.ticks_total
    days0 = p.stats["days_survived"]
    while p.in_transit and gw.market.clock.calendar.day < budget + 5:
        gw.step()
    assert not p.in_transit and p.current_station_id == dst
    assert p.stats["days_survived"] > days0
