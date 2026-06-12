"""Intelligence — the hackable faction intel network (VOID LEDGER §13.2).

A scanner component is the price of entry. At an **allied-rep** station you read
the faction's network legitimately. Anywhere else you may attempt a **hack**:

  * success reveals hidden faction data — true military strength, planned
    expansions, contraband shipments, bounty-target locations;
  * detection drops the faction's rep sharply and flags you for interdiction on
    the next route;
  * the data can be sold to the informant NPC or a rival faction for credits,
    but it goes stale after `intel_ttl_days`.

Tool gates (§14.3): hacking a *neutral* station needs a Net Cracker (tier 2);
war plans + hidden treasury need a Deep Tap (tier 3). Pure game-layer over
`GameWorld`; mutates the pilot/ship only. No `ui/`, no MARKET mutation.
"""
from __future__ import annotations
from dataclasses import dataclass, field

from game import grey


@dataclass
class IntelReport:
    faction_id: int
    faction_name: str
    acquired_day: int
    ttl_days: int
    legitimate: bool                       # True if read at an allied station
    data: dict = field(default_factory=dict)
    sold: bool = False

    def is_stale(self, day: int) -> bool:
        return day - self.acquired_day > self.ttl_days


# --------------------------------------------------------------- data build
def _compile_data(gw, faction, *, deep: bool) -> dict:
    """Assemble the intel payload. Deep access additionally reveals war plans
    and the hidden treasury figure (§13.2 / §14.3 Deep Tap)."""
    contraband_runs = [
        s.name for s in gw.universe.stations.values()
        if s.faction_id == faction.id and s.type == "black_market"]
    data = {
        "true_military_strength": round(faction.military_strength, 1),
        "controlled_stations": len(faction.controlled_stations),
        "contraband_shipments": contraband_runs[:5],
        "bounty_targets": [b.get("loan") for b in
                           getattr(gw.pilot, "bounties", [])],
    }
    if deep:
        data["hidden_treasury"] = round(faction.treasury, 1)
        data["war_plans"] = sorted(faction.at_war_with)
        data["expansionism"] = round(faction.expansionism, 3)
    return data


# --------------------------------------------------------------- access
def can_access_legitimately(gw, pilot, station) -> bool:
    """Allied-rep stations expose their network without a hack."""
    f = gw.universe.stations[station.id].faction_id
    return pilot.get_rep(f) >= gw.cfg.intel.allied_rep_gate


def access_intel(gw, pilot, station=None) -> tuple[IntelReport | None, str]:
    """Read a faction's network legitimately at an allied station. Requires a
    scanner component installed."""
    st = station or gw.universe.stations[pilot.current_station_id]
    if pilot.ship.tier("scanner") <= 0:
        return None, "no scanner installed"
    # an Intelligence Analyst certificate legitimizes access anywhere (§15)
    from game import certificates as certs
    if not (can_access_legitimately(gw, pilot, st)
            or certs.grants_legit_intel(pilot)):
        return None, "not allied — legitimate access denied (try a hack)"
    faction = gw.universe.factions[st.faction_id]
    deep = grey.tool_tier(pilot.ship) >= gw.cfg.intel.deep_tap_min_tier
    report = IntelReport(
        faction_id=faction.id, faction_name=faction.name,
        acquired_day=gw.market.clock.calendar.day,
        ttl_days=gw.cfg.intel.intel_ttl_days, legitimate=True,
        data=_compile_data(gw, faction, deep=deep))
    pilot.intel = getattr(pilot, "intel", [])
    pilot.intel.append(report)
    return report, "intel network accessed (allied)"


def hack_success_chance(gw, pilot) -> float:
    ic = gw.cfg.intel
    scanner = pilot.ship.tier("scanner")
    return min(0.95, ic.hack_base_success + ic.hack_scanner_bonus * scanner)


def attempt_hack(gw, pilot, rng, station=None) -> tuple[IntelReport | None, dict]:
    """Attempt to crack a station's network (§13.2). Returns (report|None, event).
    Detection drops faction rep hard and flags interdiction on the next route."""
    st = station or gw.universe.stations[pilot.current_station_id]
    ic = gw.cfg.intel
    faction = gw.universe.factions[st.faction_id]
    tier = grey.tool_tier(pilot.ship)
    if pilot.ship.tier("scanner") <= 0:
        return None, {"kind": "hack", "outcome": "no_scanner"}
    # tool gates: neutral stations need a Net Cracker; war plans need a Deep Tap
    if tier < ic.net_cracker_min_tier:
        return None, {"kind": "hack", "outcome": "need_net_cracker"}
    deep = tier >= ic.deep_tap_min_tier

    if rng.random() < hack_success_chance(gw, pilot):
        report = IntelReport(
            faction_id=faction.id, faction_name=faction.name,
            acquired_day=gw.market.clock.calendar.day,
            ttl_days=ic.intel_ttl_days, legitimate=False,
            data=_compile_data(gw, faction, deep=deep))
        pilot.intel = getattr(pilot, "intel", [])
        pilot.intel.append(report)
        return report, {"kind": "hack", "outcome": "success",
                        "faction": faction.id, "deep": deep}
    # detected
    pilot.adjust_rep(faction.id, -ic.detection_rep_loss)
    pilot.flagged_for_interdiction = True
    return None, {"kind": "hack", "outcome": "detected",
                  "faction": faction.id, "rep_loss": ic.detection_rep_loss}


# --------------------------------------------------------------- selling
def intel_value(gw, report: IntelReport) -> float:
    ic = gw.cfg.intel
    faction = gw.universe.factions.get(report.faction_id)
    strength = faction.military_strength if faction else 0.0
    bonus = 1.6 if "hidden_treasury" in report.data else 1.0   # deep intel worth more
    return (ic.intel_base_value + ic.intel_strength_coef * strength) * bonus


def sell_intel(gw, pilot, report: IntelReport, *,
               buyer: str = "informant") -> tuple[bool, str]:
    """Sell a still-fresh report to the informant NPC or a rival faction."""
    if report.sold:
        return False, "already sold"
    if report.is_stale(gw.market.clock.calendar.day):
        return False, "data is stale — worthless"
    value = intel_value(gw, report)
    pilot.credits += value
    report.sold = True
    return True, f"sold {report.faction_name} intel to {buyer} for {value:,.0f} cr"


def prune_stale(gw, pilot) -> int:
    """Drop stale reports from the pilot's cache. Returns count removed."""
    day = gw.market.clock.calendar.day
    cache = getattr(pilot, "intel", [])
    fresh = [r for r in cache if not r.is_stale(day)]
    removed = len(cache) - len(fresh)
    pilot.intel = fresh
    return removed
