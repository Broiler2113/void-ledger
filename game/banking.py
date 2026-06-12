"""Banking — three-tier lending + credit score (VOID LEDGER §12.1-12.3).

Three lenders, all pricing off the live MARKET policy rate (the central bank's
Taylor-rule output, §8):

  * **Central Interstellar Bank** — neutral, best terms; gated on clean credit.
  * **Faction banks** — base rate + a faction spread that narrows with rep;
    hostile rep means no access.
  * **Black-market lenders** — 3-5× base, no credit check, no collateral; a
    default posts a bounty via the loan-shark NPC.

A loan is an amortizing line item: every tick interest accrues on the balance
and a scheduled payment is billed. Insufficient cash flags a missed payment;
`default_grace` misses trigger enforcement (repossession for a secured ship
loan, otherwise the credit score craters; black-market debt posts a bounty).

The **credit score** (0-1000, starts 500) plus faction rep set the rate
multiplier applied to every offer (§12.2). Pure game-layer state living on the
pilot — fully transient, wiped on permadeath. No `ui/`, no MARKET mutation.
"""
from __future__ import annotations
from dataclasses import dataclass
from enum import Enum


class LenderTier(str, Enum):
    CENTRAL = "central"
    FACTION = "faction"
    BLACK_MARKET = "black_market"


@dataclass
class Loan:
    id: int
    tier: LenderTier
    principal: float
    balance: float
    rate_yr: float
    term_ticks: int
    payment: float                 # scheduled per-tick payment (amortized)
    opened_day: int
    secured: bool = False          # ship loan → collateral on default
    faction_id: int | None = None
    missed_payments: int = 0
    defaulted: bool = False
    repossessed: bool = False
    closed: bool = False
    bounty_posted: bool = False


# --------------------------------------------------------------- pricing
def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def credit_rate_multiplier(pilot, cfg, rep: float = 0.0) -> float:
    """Rate multiplier from credit score (and, for faction banks, rep). A high
    score / high rep pulls the multiplier down; a poor score pushes it up."""
    bc = cfg.banking
    score_term = (bc.credit_mid - pilot.credit_score) / bc.credit_span \
        * bc.credit_score_coef
    rep_term = (rep / cfg.faction.rep_max) * bc.credit_rep_coef
    mult = 1.0 + score_term - rep_term
    return _clamp(mult, bc.rate_mult_lo, bc.rate_mult_hi)


def _base_rate(gw) -> float:
    """The MARKET central bank's live policy rate (annual)."""
    return float(getattr(gw.market.macro, "rate", 0.03))


def offer_rate(gw, pilot, tier: LenderTier,
               faction_id: int | None = None) -> tuple[float | None, str]:
    """Annual rate a lender would quote, or (None, reason) if access is denied.
    Deterministic except the black-market multiplier, which is drawn fresh."""
    bc = gw.cfg.banking
    base = _base_rate(gw)
    if tier == LenderTier.CENTRAL:
        if pilot.credit_score < bc.central_min_score:
            return None, "central bank requires clean credit"
        return base * credit_rate_multiplier(pilot, gw.cfg), ""
    if tier == LenderTier.FACTION:
        if faction_id is None:
            return None, "no faction specified"
        rep = pilot.get_rep(faction_id)
        if rep < bc.faction_rep_min:
            return None, "hostile standing — faction bank refuses you"
        # spread narrows as rep rises toward allied
        rep_frac = _clamp(rep / gw.cfg.faction.rep_allied, 0.0, 1.0)
        spread = bc.faction_spread_yr * (1.0 - rep_frac)
        rate = (base + spread) * credit_rate_multiplier(pilot, gw.cfg, rep)
        return rate, ""
    if tier == LenderTier.BLACK_MARKET:
        lo, hi = bc.black_market_mult
        mult = gw._jobs_rng.uniform(lo, hi) if hasattr(gw, "_jobs_rng") else (lo + hi) / 2
        return base * mult, ""
    return None, "unknown lender"


def _max_principal(cfg, tier: LenderTier) -> float:
    bc = cfg.banking
    return {
        LenderTier.CENTRAL: bc.max_principal_central,
        LenderTier.FACTION: bc.max_principal_faction,
        LenderTier.BLACK_MARKET: bc.max_principal_black,
    }[tier]


def _amortized_payment(principal: float, rate_yr: float,
                       term_ticks: int, days_per_year: int) -> float:
    r = rate_yr / days_per_year
    if r <= 0:
        return principal / term_ticks
    return principal * r / (1.0 - (1.0 + r) ** (-term_ticks))


# --------------------------------------------------------------- lending
def take_loan(gw, pilot, tier: LenderTier, amount: float, *,
              faction_id: int | None = None,
              secured: bool = False) -> tuple[bool, str, Loan | None]:
    """Open a loan. Credits the principal to the pilot and registers the line
    item. Fails (changing nothing) if access is denied or the cap is exceeded."""
    if not pilot.alive:
        return False, "pilot is dead", None
    if amount <= 0:
        return False, "amount must be positive", None
    cap = _max_principal(gw.cfg, tier)
    if amount > cap + 1e-6:
        return False, f"exceeds {tier.value} cap of {cap:,.0f}", None
    rate, reason = offer_rate(gw, pilot, tier, faction_id)
    if rate is None:
        return False, reason, None
    term = gw.cfg.banking.loan_term_ticks
    dpy = gw.cfg.market.clock.days_per_year
    payment = _amortized_payment(amount, rate, term, dpy)
    loan = Loan(
        id=gw.next_loan_id(),
        tier=tier,
        principal=amount,
        balance=amount,
        rate_yr=rate,
        term_ticks=term,
        payment=payment,
        opened_day=gw.market.clock.calendar.day,
        secured=secured,
        faction_id=faction_id,
    )
    pilot.loans.append(loan)
    pilot.credits += amount
    return True, (f"loan {loan.id}: {amount:,.0f} cr @ {rate:.2%}/yr, "
                  f"{payment:,.0f} cr/tick for {term} ticks"), loan


def repay(gw, pilot, loan: Loan, amount: float) -> tuple[bool, str]:
    """Make an extra principal payment from cash. Closes the loan if cleared."""
    if loan.closed:
        return False, "loan already closed"
    pay = min(amount, loan.balance, pilot.credits)
    if pay <= 0:
        return False, "nothing to repay"
    pilot.credits -= pay
    loan.balance -= pay
    if loan.balance <= 1e-6:
        loan.balance = 0.0
        loan.closed = True
        _adjust_credit(gw, pilot, +gw.cfg.banking.credit_on_payment * 5)
    return True, f"repaid {pay:,.0f} cr; balance {loan.balance:,.0f}"


# --------------------------------------------------------------- per-tick
def accrue_and_bill(gw, pilot) -> list[dict]:
    """One tick of debt service across all open loans. Accrues daily interest,
    bills the scheduled payment, and runs default enforcement on `default_grace`
    misses. Returns event dicts."""
    bc = gw.cfg.banking
    dpy = gw.cfg.market.clock.days_per_year
    events: list[dict] = []
    for loan in pilot.loans:
        if loan.closed:
            continue
        # interest accrues on the outstanding balance
        loan.balance += loan.balance * (loan.rate_yr / dpy)
        due = min(loan.payment, loan.balance)
        if pilot.credits + 1e-9 >= due:
            pilot.credits -= due
            loan.balance -= due
            _adjust_credit(gw, pilot, +bc.credit_on_payment)
            if loan.balance <= 1e-6:
                loan.balance = 0.0
                loan.closed = True
                events.append({"kind": "loan_cleared", "loan": loan.id})
        else:
            loan.missed_payments += 1
            loan.defaulted = True
            _adjust_credit(gw, pilot, -bc.credit_on_default)
            events.append({"kind": "loan_missed", "loan": loan.id,
                           "missed": loan.missed_payments,
                           "balance": round(loan.balance, 2)})
            if loan.missed_payments >= bc.default_grace:
                events.append(_enforce(gw, pilot, loan))
    return events


def _enforce(gw, pilot, loan: Loan) -> dict:
    """Trigger enforcement after the grace period of missed payments."""
    bc = gw.cfg.banking
    loan.closed = True
    if loan.secured:
        # repossess the ship: it is gone, the lien is cleared
        loan.repossessed = True
        _adjust_credit(gw, pilot, -bc.credit_on_repossession)
        pilot.ship.loan_lien = 0.0
        return {"kind": "ship_repossessed", "loan": loan.id}
    if loan.tier == LenderTier.BLACK_MARKET:
        bounty = loan.balance * bc.black_default_bounty_frac
        loan.bounty_posted = True
        pilot.bounties.append({"source": "loan_shark", "loan": loan.id,
                               "amount": round(bounty, 2),
                               "day": gw.market.clock.calendar.day})
        _adjust_credit(gw, pilot, -bc.credit_on_repossession)
        return {"kind": "debt_bounty_posted", "loan": loan.id,
                "amount": round(bounty, 2)}
    # unsecured non-black-market default: credit craters, debt written off
    _adjust_credit(gw, pilot, -bc.credit_on_repossession)
    return {"kind": "debt_writeoff", "loan": loan.id,
            "balance": round(loan.balance, 2)}


def on_ship_destroyed(gw, pilot) -> list[dict]:
    """A destroyed ship turns any secured loan into unsecured written-off debt
    and tanks the credit score (§10.3, §12.2)."""
    events: list[dict] = []
    for loan in pilot.loans:
        if loan.closed or not loan.secured:
            continue
        loan.closed = True
        loan.secured = False
        _adjust_credit(gw, pilot, -gw.cfg.banking.credit_on_destruction_with_loan)
        events.append({"kind": "loan_unsecured_on_destruction",
                       "loan": loan.id, "balance": round(loan.balance, 2)})
    return events


def total_debt(pilot) -> float:
    return sum(l.balance for l in pilot.loans if not l.closed)


def _adjust_credit(gw, pilot, delta: float) -> None:
    bc = gw.cfg.banking
    pilot.credit_score = _clamp(pilot.credit_score + delta,
                                bc.credit_min, bc.credit_max)
