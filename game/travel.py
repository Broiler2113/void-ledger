"""Travel + navigation + hazard resolution (VOID LEDGER §6, §10.3-10.4).

A voyage executes one route hop. It is tick-accurate: `begin_travel` commits all
costs and computes an exact tick budget; each `advance_travel` call burns exactly
one tick, and arrival happens on the tick the budget hits zero — never sooner,
never later. The hazard (interdiction) roll fires once per route, on the first
in-transit tick, so a fixed RNG replays an identical journey.

Costs (§6.3):  fuel burned (units, valued at the live station fuel price) +
destination docking fee + optional express-lane fee. Everything is paid at
departure, so arrival is deterministic and cannot strand the pilot mid-route.

This module reads `GameWorld` for stations, routes, and live prices, and mutates
the pilot/ship. It never imports `ui/`.
"""
from __future__ import annotations
from dataclasses import dataclass, field

from sim.route import Route


@dataclass
class TravelEstimate:
    destination: int
    route: Route | None
    ticks: int
    fuel_units: float                 # fuel the ship will burn
    fuel_credits: float               # credit value of that fuel at origin price
    docking_fee: float
    express_fee: float
    total_credits: float              # §6.3 economic cost of the trip
    ok: bool
    reason: str = ""


@dataclass
class Voyage:
    origin: int
    destination: int
    route: Route
    use_express: bool
    fuel_burned: float
    ticks_total: int
    ticks_remaining: int
    hazard_rolled: bool = False
    arrived: bool = False
    log: list[str] = field(default_factory=list)


# --------------------------------------------------------------- planning
def _route_between(gw, a: int, b: int) -> Route | None:
    for r in gw.universe.graph.neighbors(a):
        if r.other(a) == b:
            return r
    return None


def voyage_ticks(cfg, ship, route: Route, use_express: bool) -> int:
    """Exact tick budget for a hop: base ticks × engine speed, halved on a
    used express lane, floored at 1."""
    t = route.distance_ticks * ship.speed_multiplier(cfg.ship)
    if use_express and route.has_express_lane:
        t *= 0.5
    return max(1, int(round(t)))


def estimate_travel(gw, pilot, dest: int, use_express: bool = False) -> TravelEstimate:
    src = pilot.current_station_id
    route = _route_between(gw, src, dest)
    if route is None:
        return TravelEstimate(dest, None, 0, 0, 0, 0, 0, 0.0, False,
                              "no direct route")
    cfg = gw.cfg
    fuel_units = pilot.ship.effective_fuel_cost(cfg.ship, route.fuel_cost)
    fuel_price = gw.station_fuel_price(src)
    fuel_credits = fuel_units * fuel_price
    docking = gw.universe.stations[dest].docking_fee
    express = route.express_fee if (use_express and route.has_express_lane) else 0.0
    ticks = voyage_ticks(cfg, pilot.ship, route, use_express)
    total = fuel_credits + docking + express
    return TravelEstimate(dest, route, ticks, fuel_units, fuel_credits,
                          docking, express, total, ok=True)


def plan_multihop(gw, pilot, dest: int, by: str = "ticks"):
    """Shortest multi-hop path from the pilot's current station (NAVCOMP §6.1).
    Returns (path station ids, total cost in `by` units)."""
    return gw.universe.graph.shortest_path(
        pilot.current_station_id, dest, by=by)


# --------------------------------------------------------------- execution
def begin_travel(gw, pilot, dest: int, use_express: bool = False) -> tuple[bool, str]:
    """Commit to a hop. Fails (and changes nothing) if already in transit, no
    route exists, or the ship lacks fuel / the pilot lacks credits for fees."""
    if not pilot.alive:
        return False, "pilot is dead"
    if pilot.in_transit:
        return False, "already underway — cannot redock until arrival"
    est = estimate_travel(gw, pilot, dest, use_express)
    if not est.ok:
        return False, est.reason
    ship = pilot.ship
    if ship.fuel_current < est.fuel_units - 1e-9:
        return False, "not enough fuel"
    fees = est.docking_fee + est.express_fee
    if pilot.credits < fees - 1e-9:
        return False, "not enough credits for fees"

    # commit: burn fuel, pay fees up front (deterministic arrival)
    ship.burn_fuel(est.fuel_units)
    pilot.credits -= fees
    # cargo insurance is billed per route (§12.4)
    from game import insurance
    insurance.charge_cargo_premium(gw, pilot)
    pilot.voyage = Voyage(
        origin=pilot.current_station_id,
        destination=dest,
        route=est.route,
        use_express=use_express,
        fuel_burned=est.fuel_units,
        ticks_total=est.ticks,
        ticks_remaining=est.ticks,
    )
    return True, (f"underway to {gw.universe.stations[dest].name}: "
                  f"{est.ticks} ticks, {est.fuel_units:.1f} fuel, "
                  f"{fees:,.0f} cr fees")


def advance_travel(gw, pilot, rng) -> list[dict]:
    """Advance the active voyage by exactly one tick. Returns event dicts
    (hazard, arrival, destruction). No-op if not in transit."""
    v: Voyage | None = pilot.voyage
    if v is None or not pilot.alive:
        return []
    events: list[dict] = []

    # hazard roll: once per route, on the first in-transit tick
    if not v.hazard_rolled:
        v.hazard_rolled = True
        ev = _roll_hazard(gw, pilot, v, rng)
        if ev is not None:
            events.append(ev)
            v.log.append(ev["kind"])
            pilot.stats["hazards_survived"] += 1
        if pilot.ship.destroyed:
            events.append(_handle_destruction(gw, pilot, v, rng))
            return events

    # burn exactly one tick
    v.ticks_remaining -= 1
    pilot.stats["distance_ticks"] += 1

    if v.ticks_remaining <= 0:
        v.arrived = True
        pilot.current_station_id = v.destination
        pilot.voyage = None
        pilot.stats["stations_visited"] += 1
        events.append({"kind": "arrival", "station": v.destination,
                       "name": gw.universe.stations[v.destination].name})
    return events


# --------------------------------------------------------------- hazards
def _roll_hazard(gw, pilot, v: Voyage, rng) -> dict | None:
    cfg = gw.cfg.hazard
    # a detected hack flags the pilot for interdiction on the next route (§13.2):
    # a faction patrol is guaranteed, and the flag clears once spent.
    if getattr(pilot, "flagged_for_interdiction", False):
        pilot.flagged_for_interdiction = False
        return _patrol(gw, pilot, v, rng)
    # interdiction odds scale with standing in the destination faction's space
    # (§5.3) and drop with a Bounty Hunter Licence (§15).
    from game import certificates as certs, reputation
    dest_faction = gw.universe.stations[v.destination].faction_id
    roll = (v.route.hazard_level * cfg.roll_scale
            * reputation.interdiction_multiplier(gw, pilot, dest_faction))
    if certs.has_certificate(pilot, certs.CertType.BOUNTY_HUNTER):
        roll *= gw.cfg.cert.bounty_interdict_relief
    if rng.random() >= roll:
        return None
    kind = _weighted_kind(cfg.kind_weights, rng)
    ship = pilot.ship
    if kind == "faction_patrol":
        return _patrol(gw, pilot, v, rng)
    if kind == "pirate":
        toll = pilot.credits * cfg.pirate_toll_frac
        if toll <= pilot.credits and toll > 0:
            pilot.credits -= toll
            return {"kind": "pirate", "outcome": "paid_toll",
                    "toll": round(toll, 2)}
        raw = rng.uniform(*cfg.pirate_damage)
        dealt = ship.take_hull_damage(gw.cfg.ship, raw)
        return {"kind": "pirate", "outcome": "fought",
                "hull_damage": round(dealt, 1),
                "hull": round(ship.hull_integrity, 1)}
    if kind == "debris":
        raw = rng.uniform(*cfg.debris_damage)
        dealt = ship.take_hull_damage(gw.cfg.ship, raw)
        return {"kind": "debris", "hull_damage": round(dealt, 1),
                "hull": round(ship.hull_integrity, 1)}
    if kind == "fuel_leak":
        frac = rng.uniform(*cfg.fuel_leak_frac)
        lost = ship.fuel_current * frac
        ship.burn_fuel(lost)
        return {"kind": "fuel_leak", "fuel_lost": round(lost, 1),
                "fuel": round(ship.fuel_current, 1)}
    return None


def _patrol(gw, pilot, v: Voyage, rng) -> dict:
    """Faction patrol scans for contraband (§10.4)."""
    cfg = gw.cfg.hazard
    ship = pilot.ship
    from game import grey, certificates as certs
    patrol_faction = gw.universe.stations[v.destination].faction_id
    # a scan can revoke any forged certificate aboard (§15)
    revoked = certs.scan_forged_certs(gw, pilot, rng)
    if not ship.has_contraband():
        out = {"kind": "faction_patrol", "outcome": "clean",
               "faction": patrol_faction}
        if revoked:
            out["revoked_certs"] = [c.value for c in revoked]
        return out
    # a Hazardous Materials Handler licence makes the carry legal — waved through
    if certs.carries_contraband_legally(pilot):
        out = {"kind": "faction_patrol", "outcome": "licensed",
               "faction": patrol_faction}
        if revoked:
            out["revoked_certs"] = [c.value for c in revoked]
        return out
    security = gw.universe.stations[v.destination].security_level
    detect_p = (min(0.95, security) * ship.smuggling_detect_mult(gw.cfg.ship)
                * grey.detection_multiplier(gw, ship)
                * certs.broker_detection_multiplier(gw, pilot))
    if rng.random() < detect_p:
        value = ship.contraband_value()
        fine = min(pilot.credits, value * cfg.contraband_fine_frac)
        pilot.credits -= fine
        pilot.adjust_rep(patrol_faction, -cfg.contraband_rep_loss)
        ship.cargo = [lot for lot in ship.cargo if not lot.contraband]  # impound
        # cargo insurance reimburses the impounded value (§12.4)
        from game import insurance
        claim = insurance.claim_cargo(gw, pilot, value)
        out = {"kind": "faction_patrol", "outcome": "caught",
               "faction": patrol_faction, "fine": round(fine, 2),
               "rep_loss": cfg.contraband_rep_loss}
        if claim is not None:
            out["cargo_claim"] = claim["payout"]
        return out
    return {"kind": "faction_patrol", "outcome": "evaded",
            "faction": patrol_faction}


def _handle_destruction(gw, pilot, v: Voyage, rng) -> dict:
    """Hull hit 0 (§10.3). LIFE insurance — not ship insurance — is the gate
    between survival and permadeath (§12.4). On destruction: ship-hull and
    cargo claims pay out, any secured loan becomes written-off unsecured debt
    and the credit score tanks. Cargo and components are gone either way."""
    from game import banking, insurance
    ship = pilot.ship
    cause = v.log[-1] if v.log else "hull failure"
    claims: list[dict] = []
    ship_claim = insurance.claim_ship(gw, pilot)
    if ship_claim is not None:
        claims.append(ship_claim)
    cargo_val = ship.cargo_value()
    if cargo_val > 0:
        cargo_claim = insurance.claim_cargo(gw, pilot, cargo_val)
        if cargo_claim is not None:
            claims.append(cargo_claim)
    debt_events = banking.on_ship_destroyed(gw, pilot)
    unsecured = banking.total_debt(pilot)

    survives = insurance.has_life_insurance(pilot)
    pilot.voyage = None
    out = {"kind": "ship_destroyed", "fatal": not survives, "cause": cause,
           "unsecured_debt": round(unsecured, 2),
           "claims": claims, "debt_events": debt_events}
    if not survives:
        pilot.die(f"ship destroyed by {cause}", gw.market.clock.calendar.day)
    return out


def _weighted_kind(weights: dict, rng) -> str:
    keys = list(weights)
    total = sum(weights.values())
    r = rng.random() * total
    cum = 0.0
    for k in keys:
        cum += weights[k]
        if r <= cum:
            return k
    return keys[-1]
