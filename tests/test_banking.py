"""VOID LEDGER VL-M5 — banking (three-tier loans, credit score) + insurance.

Covers: credit-score-driven rate multiplier, per-tier access gates and pricing,
loan origination/caps, amortized debt service moving cash and credit score,
default → enforcement (repossession, black-market bounty, write-off), the
ship-destruction loan write-off, and the three insurance policies including the
life-insurance permadeath gate and ship/cargo claims.
"""
import random

from config import VOID_DEFAULT
from game.ship import CargoLot
from game.world import GameWorld
from game import banking, insurance
from game.banking import LenderTier, Loan
from game.insurance import PolicyType


def _gw(seed=0):
    cfg = VOID_DEFAULT
    cfg.seed = seed
    gw = GameWorld.new(cfg)
    gw.attach_pilot("Tester")
    return gw


# ----------------------------------------------------------- credit score
def test_rate_multiplier_moves_with_score():
    gw = _gw()
    p = gw.pilot
    p.credit_score = 500.0
    mid = banking.credit_rate_multiplier(p, gw.cfg)
    p.credit_score = 1000.0
    high = banking.credit_rate_multiplier(p, gw.cfg)
    p.credit_score = 0.0
    low = banking.credit_rate_multiplier(p, gw.cfg)
    assert high < mid < low
    bc = gw.cfg.banking
    assert bc.rate_mult_lo <= high and low <= bc.rate_mult_hi


def test_faction_rep_narrows_rate():
    gw = _gw()
    p = gw.pilot
    fid = next(iter(gw.universe.factions))
    p.rep[fid] = 0.0
    r0, _ = banking.offer_rate(gw, p, LenderTier.FACTION, faction_id=fid)
    p.rep[fid] = gw.cfg.faction.rep_allied
    r1, _ = banking.offer_rate(gw, p, LenderTier.FACTION, faction_id=fid)
    assert r1 < r0


# ----------------------------------------------------------- access gates
def test_central_bank_requires_clean_credit():
    gw = _gw()
    p = gw.pilot
    p.credit_score = 500.0           # below central_min_score (550)
    rate, reason = banking.offer_rate(gw, p, LenderTier.CENTRAL)
    assert rate is None and "clean credit" in reason
    p.credit_score = 600.0
    rate, _ = banking.offer_rate(gw, p, LenderTier.CENTRAL)
    assert rate is not None and rate > 0


def test_faction_bank_refuses_hostile():
    gw = _gw()
    p = gw.pilot
    fid = next(iter(gw.universe.factions))
    p.rep[fid] = -50.0               # below faction_rep_min (0)
    rate, reason = banking.offer_rate(gw, p, LenderTier.FACTION, faction_id=fid)
    assert rate is None and "hostile" in reason


def test_black_market_always_available_and_dear():
    gw = _gw()
    p = gw.pilot
    base = banking._base_rate(gw)
    rate, _ = banking.offer_rate(gw, p, LenderTier.BLACK_MARKET)
    lo, hi = gw.cfg.banking.black_market_mult
    assert base * lo - 1e-9 <= rate <= base * hi + 1e-9


# ----------------------------------------------------------- origination
def test_take_loan_credits_principal_and_registers():
    gw = _gw()
    p = gw.pilot
    fid = next(iter(gw.universe.factions))
    c0 = p.credits
    ok, _, loan = banking.take_loan(gw, p, LenderTier.FACTION, 100_000.0,
                                    faction_id=fid)
    assert ok and loan in p.loans
    assert p.credits == c0 + 100_000.0
    assert loan.balance == 100_000.0 and loan.payment > 0


def test_loan_rejected_over_cap():
    gw = _gw()
    p = gw.pilot
    cap = gw.cfg.banking.max_principal_black
    ok, msg, loan = banking.take_loan(gw, p, LenderTier.BLACK_MARKET, cap + 1)
    assert not ok and loan is None and "cap" in msg


# ----------------------------------------------------------- debt service
def test_payment_reduces_balance_and_lifts_credit():
    gw = _gw()
    p = gw.pilot
    fid = next(iter(gw.universe.factions))
    banking.take_loan(gw, p, LenderTier.FACTION, 100_000.0, faction_id=fid)
    p.credits = 1_000_000.0          # plenty to pay
    score0 = p.credit_score
    bal0 = banking.total_debt(p)
    events = banking.accrue_and_bill(gw, p)
    assert banking.total_debt(p) < bal0
    assert p.credit_score > score0
    assert all(e["kind"] != "loan_missed" for e in events)


def test_missed_payment_flags_default_then_enforces():
    gw = _gw()
    p = gw.pilot
    fid = next(iter(gw.universe.factions))
    _, _, loan = banking.take_loan(gw, p, LenderTier.FACTION, 100_000.0,
                                   faction_id=fid)
    p.credits = 0.0
    grace = gw.cfg.banking.default_grace
    enforced = False
    for _ in range(grace):
        for ev in banking.accrue_and_bill(gw, p):
            if ev["kind"] in ("debt_writeoff", "ship_repossessed",
                              "debt_bounty_posted"):
                enforced = True
    assert loan.missed_payments >= grace
    assert loan.defaulted and loan.closed and enforced


def test_secured_loan_repossessed_on_default():
    gw = _gw()
    p = gw.pilot
    fid = next(iter(gw.universe.factions))
    _, _, loan = banking.take_loan(gw, p, LenderTier.FACTION, 80_000.0,
                                   faction_id=fid, secured=True)
    p.credits = 0.0
    events = []
    for _ in range(gw.cfg.banking.default_grace):
        events += banking.accrue_and_bill(gw, p)
    assert loan.repossessed
    assert any(e["kind"] == "ship_repossessed" for e in events)


def test_black_market_default_posts_bounty():
    gw = _gw()
    p = gw.pilot
    _, _, loan = banking.take_loan(gw, p, LenderTier.BLACK_MARKET, 50_000.0)
    p.credits = 0.0
    for _ in range(gw.cfg.banking.default_grace):
        banking.accrue_and_bill(gw, p)
    assert loan.bounty_posted
    assert p.bounties and p.bounties[0]["source"] == "loan_shark"


def test_repay_closes_loan_and_boosts_credit():
    gw = _gw()
    p = gw.pilot
    fid = next(iter(gw.universe.factions))
    _, _, loan = banking.take_loan(gw, p, LenderTier.FACTION, 40_000.0,
                                   faction_id=fid)
    p.credits = 1_000_000.0
    score0 = p.credit_score
    ok, _ = banking.repay(gw, p, loan, loan.balance)
    assert ok and loan.closed and loan.balance == 0.0
    assert p.credit_score > score0


def test_ship_destruction_writes_off_secured_loan():
    gw = _gw()
    p = gw.pilot
    fid = next(iter(gw.universe.factions))
    _, _, loan = banking.take_loan(gw, p, LenderTier.FACTION, 90_000.0,
                                   faction_id=fid, secured=True)
    score0 = p.credit_score
    events = banking.on_ship_destroyed(gw, p)
    assert loan.closed and not loan.secured
    assert p.credit_score < score0
    assert any(e["kind"] == "loan_unsecured_on_destruction" for e in events)


# ----------------------------------------------------------- insurance
def test_buy_life_insurance_charges_and_gates_survival():
    gw = _gw()
    p = gw.pilot
    assert not insurance.has_life_insurance(p)
    c0 = p.credits
    ok, _, pol = insurance.buy_policy(gw, p, PolicyType.LIFE)
    assert ok and pol.ptype == PolicyType.LIFE
    assert p.credits == c0 - gw.cfg.insurance.life_premium_flat
    assert insurance.has_life_insurance(p)


def test_ship_claim_pays_replacement_minus_deductible():
    gw = _gw()
    p = gw.pilot
    insurance.buy_policy(gw, p, PolicyType.SHIP)
    c0 = p.credits
    ic = gw.cfg.insurance
    val = p.ship.purchase_value
    expect = val * ic.ship_payout_frac - val * ic.ship_deductible_frac
    claim = insurance.claim_ship(gw, p)
    assert claim is not None
    assert abs(p.credits - (c0 + expect)) < 1e-6
    assert not insurance.get_policy(p, PolicyType.SHIP)   # one-shot, consumed


def test_cargo_premium_charged_per_route_and_claim_pays():
    gw = _gw()
    p = gw.pilot
    p.ship.cargo.append(CargoLot(good="Ore", units=10, unit_cost=100.0))
    ok, _, _ = insurance.buy_policy(gw, p, PolicyType.CARGO)
    assert ok
    c0 = p.credits
    ev = insurance.charge_cargo_premium(gw, p)
    assert ev["kind"] == "premium_paid"
    assert p.credits < c0
    # a claim reimburses the cargo value
    c1 = p.credits
    claim = insurance.claim_cargo(gw, p, 1_000.0)
    assert claim is not None and p.credits == c1 + 1_000.0


def test_policy_lapses_when_premium_unaffordable():
    gw = _gw()
    p = gw.pilot
    insurance.buy_policy(gw, p, PolicyType.LIFE)
    pol = insurance.get_policy(p, PolicyType.LIFE)
    pol.ticks_remaining = 1          # force renewal next tick
    p.credits = 0.0
    events = insurance.tick_policies(gw, p)
    assert any(e["kind"] == "policy_lapsed" for e in events)
    assert not insurance.has_life_insurance(p)


def test_buy_policy_replaces_existing_of_same_type():
    gw = _gw()
    p = gw.pilot
    insurance.buy_policy(gw, p, PolicyType.LIFE)
    insurance.buy_policy(gw, p, PolicyType.LIFE)
    lifes = [pol for pol in p.policies if pol.ptype == PolicyType.LIFE]
    assert len(lifes) == 1
