"""Grey economy — contraband, war profiteering, hacking tools (VOID LEDGER §14).

Three interlocking illegal systems, all transacted at the network's black-market
nodes:

  * **Contraband** (§14.1): flagged goods (narcotics, weapons, stolen data cores,
    unlicensed tech). Legal factions refuse them; black-market nodes pay a
    premium. Carrying them without a smuggling bay spikes detection at security
    scans (handled in travel); repeat offences earn a docking ban.
  * **War profiteering** (§14.2): a war makes the *losing* faction pay premium
    for weapons / medical supplies / fuel and the *winning* faction pay premium
    for intelligence. Supplying both sides is the play; the opportunities are
    surfaced for the FACTION INTEL feed.
  * **Hacking tools** (§14.3): three tiers of software sold only at black-market
    nodes — scanner spoof, net cracker, deep tap. They are contraband if scanned
    and are destroyed with the ship.

Pure game-layer logic over `GameWorld`; mutates the pilot/ship only. No `ui/`,
no MARKET mutation.
"""
from __future__ import annotations

from game.ship import CargoLot


# --------------------------------------------------------------- helpers
def is_black_market(station) -> bool:
    return station.type == "black_market"


def is_contraband_good(cfg, good: str) -> bool:
    return good in cfg.grey.contraband_goods


def docking_banned(gw, pilot, faction_id: int) -> bool:
    """A rep below the hard lock threshold (§5.3 / §14.1 repeat offences) means
    the faction bans the pilot from docking at its stations."""
    return pilot.get_rep(faction_id) < gw.cfg.faction.rep_lock


# --------------------------------------------------------------- contraband
def contraband_buy_price(gw, station, good: str) -> float | None:
    """Acquisition price for a contraband good. Only black-market nodes deal;
    legal factions refuse (None)."""
    gc = gw.cfg.grey
    if not is_contraband_good(gw.cfg, good):
        return None
    base = gc.contraband_base_price.get(good)
    if base is None:
        return None
    if is_black_market(station):
        return base * gc.black_market_buy_mult
    return None if gc.legal_refuse else base


def contraband_sell_price(gw, station, good: str) -> float | None:
    """Resale price. Black-market nodes pay the premium; legal nodes refuse."""
    gc = gw.cfg.grey
    if not is_contraband_good(gw.cfg, good):
        return None
    base = gc.contraband_base_price.get(good)
    if base is None:
        return None
    if is_black_market(station):
        return base * gc.black_market_sell_mult
    return None if gc.legal_refuse else base


def buy_contraband(gw, pilot, good: str, units: float) -> tuple[bool, str]:
    """Acquire contraband at the pilot's current (black-market) station."""
    if not pilot.alive:
        return False, "pilot is dead"
    station = gw.universe.stations[pilot.current_station_id]
    price = contraband_buy_price(gw, station, good)
    if price is None:
        return False, "no contraband market here"
    cost = price * units
    if pilot.credits < cost - 1e-9:
        return False, "not enough credits"
    if pilot.ship.cargo_free(gw.cfg.ship) < units - 1e-9:
        return False, "not enough cargo space"
    pilot.credits -= cost
    pilot.ship.cargo.append(CargoLot(good=good, units=units,
                                     unit_cost=price, contraband=True))
    return True, f"bought {units:g} {good} for {cost:,.0f} cr"


def sell_contraband(gw, pilot, good: str, units: float) -> tuple[bool, str]:
    """Sell contraband from the hold at the current (black-market) station."""
    if not pilot.alive:
        return False, "pilot is dead"
    station = gw.universe.stations[pilot.current_station_id]
    price = contraband_sell_price(gw, station, good)
    if price is None:
        return False, "no contraband market here"
    held = sum(lot.units for lot in pilot.ship.cargo
               if lot.good == good and lot.contraband)
    if held < units - 1e-9:
        return False, "not enough contraband aboard"
    _remove_units(pilot.ship, good, units)
    revenue = price * units
    pilot.credits += revenue
    return True, f"sold {units:g} {good} for {revenue:,.0f} cr"


def _remove_units(ship, good: str, units: float) -> None:
    remaining = units
    for lot in ship.cargo:
        if remaining <= 1e-9:
            break
        if lot.good == good and lot.contraband:
            take = min(lot.units, remaining)
            lot.units -= take
            remaining -= take
    ship.cargo = [lot for lot in ship.cargo if lot.units > 1e-9]


# --------------------------------------------------------------- detection
def detection_multiplier(gw, ship) -> float:
    """Extra multiplier on smuggling-detection odds from a scanner-spoof tool
    (§14.3 tier 1). 1.0 if none installed."""
    if "scanner_spoof" in ship.tools:
        return gw.cfg.grey.scanner_spoof_detect_mult
    return 1.0


# --------------------------------------------------------------- war profiteering
def war_profiteering_opportunities(gw) -> list[dict]:
    """Premium-buying opportunities created by active wars (§14.2). The weaker
    belligerent buys weapons/medical/fuel dear; the stronger buys intel dear.
    Surfaced in the FACTION INTEL feed."""
    gc = gw.cfg.grey
    factions = gw.universe.factions
    seen: set[tuple[int, int]] = set()
    out: list[dict] = []
    for fid, f in factions.items():
        for eid in f.at_war_with:
            key = (min(fid, eid), max(fid, eid))
            if key in seen or eid not in factions:
                continue
            seen.add(key)
            enemy = factions[eid]
            if f.military_strength <= enemy.military_strength:
                loser, winner = f, enemy
            else:
                loser, winner = enemy, f
            out.append({
                "loser": loser.id, "loser_name": loser.name,
                "winner": winner.id, "winner_name": winner.name,
                "loser_buys": list(gc.war_loser_goods),
                "winner_buys": list(gc.war_winner_goods),
                "premium": gc.war_premium,
            })
    return out


def war_demand_multiplier(gw, station, good: str) -> float:
    """Price multiplier a station pays for `good` given its faction's war state.
    1.0 when there is no profiteering demand."""
    gc = gw.cfg.grey
    factions = gw.universe.factions
    f = factions.get(station.faction_id)
    if f is None or not f.at_war:
        return 1.0
    # is this faction the weaker (losing) side of any of its wars?
    losing = any(f.military_strength <= factions[e].military_strength
                 for e in f.at_war_with if e in factions)
    if losing and good in gc.war_loser_goods:
        return gc.war_premium
    if not losing and good in gc.war_winner_goods:
        return gc.war_premium
    return 1.0


# --------------------------------------------------------------- hacking tools
def buy_hacking_tool(gw, pilot, tool: str) -> tuple[bool, str]:
    """Buy a hacking tool at a black-market node (§14.3). Deep Tap requires
    allied-level scanner hardware aboard."""
    gc = gw.cfg.grey
    if not pilot.alive:
        return False, "pilot is dead"
    if tool not in gc.hacking_tools:
        return False, "unknown tool"
    station = gw.universe.stations[pilot.current_station_id]
    if not is_black_market(station):
        return False, "hacking tools are sold only at black-market nodes"
    if tool == "deep_tap" and pilot.ship.tier("scanner") < gc.deep_tap_scanner_req:
        # a Black Market Broker licence unlocks the tier-3 purchase regardless
        # of scanner hardware (§15)
        from game import certificates as certs
        if not certs.can_buy_deep_tap(pilot):
            return False, ("Deep Tap needs allied-level scanner hardware "
                           "or a Black Market Broker licence")
    price = gc.tool_prices[tool]
    if pilot.credits < price - 1e-9:
        return False, "not enough credits"
    pilot.credits -= price
    pilot.ship.tools[tool] = gc.hacking_tools[tool]
    return True, f"installed {tool} (tier {gc.hacking_tools[tool]})"


def tool_tier(ship) -> int:
    """Highest hacking-tool tier installed (0 if none)."""
    return max(ship.tools.values(), default=0)
