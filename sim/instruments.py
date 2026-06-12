"""Shorts, American options, margin accounts + forced-liquidation (M6).

This module owns three things the matcher in `exchange.py` deliberately does
NOT:

  1. Account-level margin math — equity, gross exposure, maintenance breach.
  2. The forced-liquidation CASCADE — the built-in crash amplifier. A breached
     account dumps positions via market orders into whatever resting liquidity
     remains; those fills move the price, which can push the next account under
     water, and so on. This is the second critical path (TDD §11) and is
     unit-tested in tests/test_margin.py.
  3. American options — CRR binomial fair value, contracts with their own order
     books, an arbitrage desk that quotes within ±band of fair value, and
     cash-settlement at expiry.

Margin in v1 is computed on STOCK positions only (long leverage + shorts).
Options are premium-settled at trade time and cash-settled at expiry; folding
option Greeks into the maintenance requirement is a v2 refinement.

Rust-port candidate alongside the matcher.
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from sim.exchange import Order, OrderKind, Side

if TYPE_CHECKING:
    from sim.model import Market


# ===================================================================== options

class OptionRight(str, Enum):
    CALL = "call"
    PUT = "put"


@dataclass
class OptionContract:
    id: int                      # used as instrument_id on the exchange
    underlying_id: int           # company id
    right: OptionRight
    strike: float
    expiry_day: int              # absolute calendar day
    multiplier: float = 100.0


# ----------------------------------------------------------- CRR binomial

def crr_price(spot: float, strike: float, rate: float, vol: float,
              t_years: float, right: OptionRight, steps: int = 48) -> float:
    """American option fair value via a Cox-Ross-Rubinstein binomial tree.

    Per-share price (multiply by contract multiplier for a contract premium).
    Early exercise is checked at every node, which is what makes the American
    put worth strictly more than its European twin.
    """
    is_call = right == OptionRight.CALL
    if t_years <= 0 or vol <= 0 or spot <= 0:
        return max(0.0, (spot - strike) if is_call else (strike - spot))

    dt = t_years / steps
    u = math.exp(vol * math.sqrt(dt))
    d = 1.0 / u
    disc = math.exp(-rate * dt)
    # risk-neutral up probability; clamp for degenerate (low-vol / high-rate) trees
    p = (math.exp(rate * dt) - d) / (u - d)
    p = min(1.0, max(0.0, p))

    # terminal payoffs
    values = []
    for j in range(steps + 1):
        s = spot * (u ** j) * (d ** (steps - j))
        values.append(max(0.0, (s - strike) if is_call else (strike - s)))

    # roll back, applying the American early-exercise test at each node
    for i in range(steps - 1, -1, -1):
        for j in range(i + 1):
            s = spot * (u ** j) * (d ** (i - j))
            cont = disc * (p * values[j + 1] + (1 - p) * values[j])
            exercise = max(0.0, (s - strike) if is_call else (strike - s))
            values[j] = cont if cont > exercise else exercise
    return values[0]


def realized_vol(book, floor: float = 0.10, cap: float = 2.0) -> float:
    """Annualized realized vol from a stock book's recent daily closes."""
    if book is None or len(book.recent_prices) < 5:
        return floor
    prices = [p for p in book.recent_prices if p and p > 0]
    if len(prices) < 5:
        return floor
    rets = [math.log(prices[i] / prices[i - 1]) for i in range(1, len(prices))]
    n = len(rets)
    mean = sum(rets) / n
    var = sum((r - mean) ** 2 for r in rets) / max(1, n - 1)
    vol = math.sqrt(var) * math.sqrt(252.0)
    return min(cap, max(floor, vol))


def option_fair_value(model: "Market", opt: OptionContract) -> float:
    """Per-share CRR fair value for a listed contract, marked to today."""
    co = model.companies.get(opt.underlying_id)
    if co is None or co.stock_price <= 0:
        return 0.0
    book = model.exchange.books.get(opt.underlying_id)
    vol = realized_vol(book)
    days_left = max(0, opt.expiry_day - model.clock.calendar.day)
    t = days_left / model.cfg.clock.days_per_year
    return crr_price(co.stock_price, opt.strike, model.macro.rate, vol, t, opt.right)


# ===================================================================== margin

@dataclass
class MarginAccount:
    owner_id: int
    cash: float = 0.0
    # signed share holdings: long = positive, short = negative
    holdings: dict[int, float] = field(default_factory=dict)
    option_holdings: dict[int, float] = field(default_factory=dict)
    borrow_fee_accrued: float = 0.0

    def equity(self, mark_prices: dict[int, float]) -> float:
        return account_equity(self, mark_prices)

    def required_margin(self, mark_prices: dict[int, float], mm: float) -> float:
        return mm * gross_stock_exposure(self, mark_prices)


# ----------------------------------------------------------- account math
# These operate structurally on anything carrying `.cash` + `.holdings`
# (both Investor and MarginAccount), so the same margin logic covers every
# participant without an inheritance hierarchy.

def account_equity(acct, marks: dict[int, float]) -> float:
    """Cash plus signed mark-to-market of stock holdings.

    A short (negative qty) subtracts value as the price rises — exactly the
    liability that eats into equity and triggers a buy-to-cover.
    """
    eq = acct.cash
    for inst_id, qty in acct.holdings.items():
        eq += qty * marks.get(inst_id, 0.0)
    return eq


def gross_stock_exposure(acct, marks: dict[int, float]) -> float:
    """Sum of |position| × price — longs and shorts both consume margin."""
    return sum(abs(qty) * marks.get(inst_id, 0.0)
               for inst_id, qty in acct.holdings.items())


def is_breached(acct, marks: dict[int, float], mm: float) -> bool:
    gross = gross_stock_exposure(acct, marks)
    if gross <= 0:
        return False
    return account_equity(acct, marks) < mm * gross


def _marks(model: "Market") -> dict[int, float]:
    return {cid: c.stock_price for cid, c in model.companies.items()}


def _all_accounts(model: "Market") -> list:
    accts = list(model.investors.values())
    if model.player is not None:
        accts.append(model.player.account)
    return accts


# ----------------------------------------------------------- borrow fee

def accrue_borrow_fees(model: "Market") -> None:
    """Daily short-borrow carry: holders of negative positions pay
    borrow_fee_yr / days_per_year on the short market value each tick."""
    rate = model.cfg.market.borrow_fee_yr / model.cfg.clock.days_per_year
    marks = _marks(model)
    for acct in _all_accounts(model):
        short_val = sum(max(0.0, -qty) * marks.get(i, 0.0)
                        for i, qty in acct.holdings.items())
        if short_val <= 0:
            continue
        fee = short_val * rate
        acct.cash -= fee
        if hasattr(acct, "borrow_fee_accrued"):
            acct.borrow_fee_accrued += fee


# ----------------------------------------------------------- the cascade

def mark_to_market(model: "Market") -> list[int]:
    """Return the owner_ids of every account currently breaching maintenance."""
    marks = _marks(model)
    mm = model.cfg.market.maintenance_margin
    return [acct.owner_id for acct in _all_accounts(model)
            if is_breached(acct, marks, mm)]


def _liquidate_account(model: "Market", acct, marks: dict[int, float],
                       fraction: float = 0.5) -> list:
    """Dump a chunk of the account's single largest position via a MARKET
    order, hitting whatever liquidity rests on the book.

    Longs are sold, shorts are bought to cover. We reduce one position per
    call so the price prints between liquidations and the next mark sees the
    move — that's the amplification channel.
    """
    if not acct.holdings:
        return []
    # largest absolute notional position
    inst_id, qty = max(acct.holdings.items(),
                       key=lambda kv: abs(kv[1]) * marks.get(kv[0], 0.0))
    if qty == 0:
        return []
    reduce_qty = abs(qty) * fraction
    if reduce_qty <= 0:
        return []
    side = Side.SELL if qty > 0 else Side.BUY
    order = Order(
        id=model.new_id(),
        account_id=acct.owner_id,
        instrument_id=inst_id,
        side=side,
        kind=OrderKind.MARKET,
        qty=reduce_qty,
        ts=model.clock.calendar.day,
    )
    return model.exchange.post_order(order, model)


def _account_label(model: "Market", acct) -> str:
    """A human name for an account in the news feed."""
    if model.player is not None and acct is model.player.account:
        return "the player"
    inv = model.investors.get(acct.owner_id)
    if inv is not None:
        return f"a {inv.archetype.value} investor"
    return f"account #{acct.owner_id}"


def _announce_margin_call(model: "Market", acct, marks: dict[int, float],
                          mm: float) -> None:
    from sim.events import Event, EventKind
    eq = account_equity(acct, marks)
    gross = gross_stock_exposure(acct, marks)
    model.events.emit(Event(
        day=model.clock.calendar.day,
        kind=EventKind.MARGIN_CALL,
        payload={"owner_id": acct.owner_id, "equity": eq, "gross": gross,
                 "is_player": model.player is not None
                              and acct is model.player.account},
        narration=(f"Margin call: {_account_label(model, acct)} breaches "
                   f"maintenance (equity ${eq:,.0f} vs ${mm * gross:,.0f} "
                   f"required) — positions force-liquidated"),
    ))


def run_cascade(model: "Market", max_rounds: int = 20) -> list:
    """Forced-liquidation loop. Runs until no account breaches or no liquidity
    remains to absorb the selling (whichever comes first).

    Returns every trade generated so the caller can fold them into the tick's
    trade log. Terminates deterministically: if a round produces zero fills
    (dry book), the margin calls go unmet and we stop rather than spin.
    """
    all_trades: list = []
    announced: set = set()       # owner_ids already in the news feed this cascade
    for _ in range(max_rounds):
        marks = _marks(model)
        mm = model.cfg.market.maintenance_margin
        breached = [a for a in _all_accounts(model) if is_breached(a, marks, mm)]
        if not breached:
            break
        for acct in breached:
            if acct.owner_id not in announced:
                announced.add(acct.owner_id)
                _announce_margin_call(model, acct, marks, mm)
        round_trades: list = []
        for acct in breached:
            round_trades.extend(_liquidate_account(model, acct, marks))
        if not round_trades:
            break  # no liquidity to absorb the forced sells; calls unmet
        all_trades.extend(round_trades)
        # forced fills moved prices — refresh stock marks before re-checking
        model.exchange._publish_prices(model)
    return all_trades


# ===================================================================== options
#                              listing / quoting / expiry settlement

def refresh_options(model: "Market", n_underlyings: int = 5,
                    days_to_expiry: int = 63) -> None:
    """List a fresh ATM call+put on the largest public names that lack a live
    chain. Called at bootstrap and once per quarter."""
    active = {opt.underlying_id for opt in model.options.values()}
    pubs = [c for c in model.companies.values()
            if c.is_public and c.stock_price > 0]
    pubs.sort(key=lambda c: c.market_cap, reverse=True)
    expiry = model.clock.calendar.day + days_to_expiry
    for co in pubs[:n_underlyings]:
        if co.id in active:
            continue
        strike = round(co.stock_price, 2)
        for right in (OptionRight.CALL, OptionRight.PUT):
            oid = model.new_id()
            opt = OptionContract(id=oid, underlying_id=co.id, right=right,
                                 strike=strike, expiry_day=expiry)
            model.options[oid] = opt
            book = model.exchange.book_for(oid)
            book.last_trade_price = option_fair_value(model, opt) * opt.multiplier


def arb_quote_options(model: "Market") -> None:
    """The arbitrage desk posts two-sided quotes within ±arb_band of CRR fair
    value on every live option, anchoring prices to model value."""
    desk = model.arb_desk
    if desk is None:
        return
    band = model.cfg.market.option_arb_band
    for opt in model.options.values():
        fair = option_fair_value(model, opt) * opt.multiplier
        if fair <= 0:
            continue
        bid = fair * (1 - band)
        ask = fair * (1 + band)
        for side, price in ((Side.BUY, bid), (Side.SELL, ask)):
            model.exchange.post_order(Order(
                id=model.new_id(), account_id=desk.owner_id,
                instrument_id=opt.id, side=side, kind=OrderKind.LIMIT,
                qty=10.0, price=price, ts=model.clock.calendar.day,
            ), model)


def settle_expiries(model: "Market") -> None:
    """Cash-settle and delist every option whose expiry has arrived.

    Each long receives intrinsic × multiplier; each writer pays the same.
    Longs and shorts net to zero per contract, so cash is conserved.
    """
    day = model.clock.calendar.day
    desk = model.arb_desk
    holders = _all_accounts(model) + ([desk] if desk is not None else [])
    for oid, opt in list(model.options.items()):
        if opt.expiry_day > day:
            continue
        co = model.companies.get(opt.underlying_id)
        spot = co.stock_price if co else 0.0
        if opt.right == OptionRight.CALL:
            intrinsic = max(0.0, spot - opt.strike)
        else:
            intrinsic = max(0.0, opt.strike - spot)
        payoff = intrinsic * opt.multiplier
        for acct in holders:
            q = acct.option_holdings.pop(oid, 0.0)
            if q != 0.0 and payoff != 0.0:
                acct.cash += q * payoff
        del model.options[oid]
        model.exchange.books.pop(oid, None)
