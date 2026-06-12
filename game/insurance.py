"""Insurance — ship / cargo / life policies and their claims (VOID LEDGER §12.4).

Three policies, bought at any bank branch or black-market node:

  * **Ship insurance** — pays the hull replacement value (minus a deductible)
    when the ship is destroyed. Premium = % of ship value per term.
  * **Cargo insurance** — pays the value of cargo lost to interdiction or
    destruction. Premium = % of cargo value, charged per route.
  * **Life insurance** — the pilot survives ship destruction instead of
    permadeath. Flat premium per term. This is THE gate between cautious play
    and serious risk (§12.4).

Term policies (ship, life) re-bill their premium every `policy_term_ticks`; a
premium you can't afford lapses the policy. Cargo premiums are charged per
voyage. All state is transient pilot state, wiped on permadeath. No `ui/`, no
MARKET mutation.
"""
from __future__ import annotations
from dataclasses import dataclass
from enum import Enum


class PolicyType(str, Enum):
    SHIP = "ship"
    CARGO = "cargo"
    LIFE = "life"


@dataclass
class Policy:
    id: int
    ptype: PolicyType
    premium: float                 # term premium (ship/life) or per-route (cargo)
    term_ticks: int
    ticks_remaining: int
    coverage_value: float          # snapshot used to size a claim
    active: bool = True


# --------------------------------------------------------------- quoting
def quote(gw, pilot, ptype: PolicyType) -> float:
    ic = gw.cfg.insurance
    if ptype == PolicyType.SHIP:
        return pilot.ship.purchase_value * ic.ship_premium_frac
    if ptype == PolicyType.LIFE:
        return ic.life_premium_flat
    if ptype == PolicyType.CARGO:
        return pilot.ship.cargo_value() * ic.cargo_premium_frac
    return 0.0


def get_policy(pilot, ptype: PolicyType) -> Policy | None:
    for p in pilot.policies:
        if p.active and p.ptype == ptype:
            return p
    return None


def has_life_insurance(pilot) -> bool:
    return get_policy(pilot, PolicyType.LIFE) is not None


# --------------------------------------------------------------- buying
def buy_policy(gw, pilot, ptype: PolicyType) -> tuple[bool, str, Policy | None]:
    """Buy (or replace) a policy, charging the first premium up front."""
    if not pilot.alive:
        return False, "pilot is dead", None
    ic = gw.cfg.insurance
    premium = quote(gw, pilot, ptype)
    if ptype == PolicyType.CARGO and premium <= 0:
        return False, "no cargo to insure", None
    # ship/life charge the first term premium now; cargo charges per route
    upfront = 0.0 if ptype == PolicyType.CARGO else premium
    if pilot.credits < upfront - 1e-9:
        return False, "cannot afford the premium", None
    pilot.credits -= upfront
    if upfront > 0:
        _credit_for_premium(gw, pilot)
    # replace any existing policy of this type
    pilot.policies = [p for p in pilot.policies if p.ptype != ptype]
    cover = (pilot.ship.purchase_value if ptype == PolicyType.SHIP
             else pilot.ship.cargo_value() if ptype == PolicyType.CARGO
             else 0.0)
    pol = Policy(
        id=gw.next_policy_id(),
        ptype=ptype,
        premium=premium,
        term_ticks=ic.policy_term_ticks,
        ticks_remaining=ic.policy_term_ticks,
        coverage_value=cover,
    )
    pilot.policies.append(pol)
    if ptype == PolicyType.SHIP:
        pilot.ship.insured = True
    return True, f"{ptype.value} policy {pol.id} bound; premium {premium:,.0f} cr", pol


# --------------------------------------------------------------- per-tick
def tick_policies(gw, pilot) -> list[dict]:
    """Age term policies; re-bill the premium when a term elapses. An unaffordable
    renewal lapses the policy."""
    events: list[dict] = []
    for pol in pilot.policies:
        if not pol.active or pol.ptype == PolicyType.CARGO:
            continue                      # cargo is billed per route, not per tick
        pol.ticks_remaining -= 1
        if pol.ticks_remaining > 0:
            continue
        # term elapsed — re-bill
        premium = quote(gw, pilot, pol.ptype) if pol.ptype == PolicyType.SHIP \
            else pol.premium
        if pilot.credits + 1e-9 >= premium:
            pilot.credits -= premium
            pol.ticks_remaining = pol.term_ticks
            pol.premium = premium
            _credit_for_premium(gw, pilot)
            events.append({"kind": "premium_paid", "policy": pol.id,
                           "type": pol.ptype.value, "premium": round(premium, 2)})
        else:
            pol.active = False
            if pol.ptype == PolicyType.SHIP:
                pilot.ship.insured = False
            events.append({"kind": "policy_lapsed", "policy": pol.id,
                           "type": pol.ptype.value})
    _prune(pilot)
    return events


def charge_cargo_premium(gw, pilot) -> dict | None:
    """Charge the per-route cargo premium at voyage start, if a cargo policy is
    active. Lapses the policy if it can't be paid."""
    pol = get_policy(pilot, PolicyType.CARGO)
    if pol is None:
        return None
    premium = pilot.ship.cargo_value() * gw.cfg.insurance.cargo_premium_frac
    if premium <= 0:
        return None
    if pilot.credits + 1e-9 >= premium:
        pilot.credits -= premium
        pol.coverage_value = pilot.ship.cargo_value()
        _credit_for_premium(gw, pilot)
        return {"kind": "premium_paid", "policy": pol.id, "type": "cargo",
                "premium": round(premium, 2)}
    pol.active = False
    _prune(pilot)
    return {"kind": "policy_lapsed", "policy": pol.id, "type": "cargo"}


# --------------------------------------------------------------- claims
def claim_ship(gw, pilot) -> dict | None:
    """Hull claim on destruction: pays replacement value minus deductible."""
    pol = get_policy(pilot, PolicyType.SHIP)
    if pol is None:
        return None
    ic = gw.cfg.insurance
    gross = pol.coverage_value * ic.ship_payout_frac
    payout = max(0.0, gross - pol.coverage_value * ic.ship_deductible_frac)
    pilot.credits += payout
    pol.active = False
    _prune(pilot)
    return {"kind": "insurance_claim", "type": "ship", "payout": round(payout, 2)}


def claim_cargo(gw, pilot, lost_value: float) -> dict | None:
    """Cargo claim when a lot is impounded or destroyed."""
    pol = get_policy(pilot, PolicyType.CARGO)
    if pol is None or lost_value <= 0:
        return None
    payout = lost_value * gw.cfg.insurance.cargo_payout_frac
    pilot.credits += payout
    return {"kind": "insurance_claim", "type": "cargo", "payout": round(payout, 2)}


def _credit_for_premium(gw, pilot) -> None:
    from game.banking import _adjust_credit
    _adjust_credit(gw, pilot, +gw.cfg.banking.credit_on_premium)


def _prune(pilot) -> None:
    pilot.policies = [p for p in pilot.policies if p.active]
