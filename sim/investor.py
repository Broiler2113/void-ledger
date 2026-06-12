"""Investor agents — six adaptive archetypes (TDD §5.2).

Each tick every investor reads public info and submits limit orders for
some subset of instruments. Orders are good-for-day; books reset after
match_all. Personal P&L drives slow parameter drift each quarter, and
since every investor trades from their own cash, winners naturally
compound and losers shrink — the population mix shifts on its own.

In M4 we cover stocks only. Shorts/options reuse the same `Investor`
state via M6 — no archetype rework needed.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from sim.exchange import Order, OrderKind, Side

if TYPE_CHECKING:
    from sim.model import Market


class Archetype(str, Enum):
    VALUE = "value"
    MOMENTUM = "momentum"
    PANIC = "panic"
    PASSIVE = "passive"
    CONTRARIAN = "contrarian"
    MARKET_MAKER = "market_maker"


@dataclass
class Investor:
    id: int
    archetype: Archetype
    cash: float = 0.0
    holdings: dict[int, float] = field(default_factory=dict)
    pnl_history: list[float] = field(default_factory=list)
    last_net_worth: float = 0.0
    params: dict[str, float] = field(default_factory=dict)

    # required by exchange._find_account
    @property
    def owner_id(self) -> int:
        return self.id

    # alias so MarginAccount semantics line up with Investor in M4 settlement.
    # In M6 stock shorts live as NEGATIVE entries in `holdings` (signed), so
    # this stays as a vestigial placeholder; option positions land here.
    short_holdings: dict[int, float] = field(default_factory=dict)
    option_holdings: dict[int, float] = field(default_factory=dict)

    def net_worth(self, mark_prices: dict[int, float]) -> float:
        nw = self.cash
        for inst_id, qty in self.holdings.items():
            nw += qty * mark_prices.get(inst_id, 0.0)
        return nw

    # ---------------------------------------------------------- per-tick
    def trade(self, model: "Market") -> None:
        if self.archetype == Archetype.VALUE:
            _trade_value(self, model)
        elif self.archetype == Archetype.MOMENTUM:
            _trade_momentum(self, model)
        elif self.archetype == Archetype.PANIC:
            _trade_panic(self, model)
        elif self.archetype == Archetype.PASSIVE:
            _trade_passive(self, model)
        elif self.archetype == Archetype.CONTRARIAN:
            _trade_contrarian(self, model)
        elif self.archetype == Archetype.MARKET_MAKER:
            _trade_market_maker(self, model)

    # ---------------------------------------------------------- per-quarter
    def adapt(self, model: "Market") -> None:
        """Track quarterly net-worth return; nudge parameters slightly.

        The macro feedback (capital follows winners) is automatic since
        winners accumulate cash. This just adds a small per-knob drift.
        """
        mark = {cid: c.stock_price for cid, c in model.companies.items()}
        nw = self.net_worth(mark)
        if self.last_net_worth > 0:
            ret = (nw - self.last_net_worth) / self.last_net_worth
            self.pnl_history.append(ret)
            if len(self.pnl_history) > 16:
                self.pnl_history = self.pnl_history[-16:]
        self.last_net_worth = nw
        # tiny drift on numeric params toward whatever helped most recently
        step = 0.02
        for k in list(self.params.keys()):
            shock = model.np_rng.normal(0.0, step)
            self.params[k] = max(1e-6, self.params[k] * (1 + shock))


# ----------------------------------------------------------------- helpers

def _post_limit(model: "Market", inv: Investor, instrument_id: int,
                side: Side, qty: float, price: float) -> None:
    if qty <= 0 or price <= 0:
        return
    if side == Side.BUY and inv.cash < qty * price:
        # size down to what cash allows
        qty = inv.cash / price * 0.95
        if qty <= 0:
            return
    if side == Side.SELL:
        held = inv.holdings.get(instrument_id, 0.0)
        if held <= 0:
            return
        qty = min(qty, held)
    order = Order(
        id=model.new_id(),
        account_id=inv.id,
        instrument_id=instrument_id,
        side=side, kind=OrderKind.LIMIT,
        qty=qty, price=price,
        ts=model.clock.calendar.day,
    )
    model.exchange.post_order(order, model)


def _post_short(model: "Market", inv: Investor, instrument_id: int,
                qty: float, price: float) -> None:
    """Open or add to a short, sized so post-trade gross exposure stays within
    the initial-margin limit (equity / initial_margin). Selling drives
    `holdings` negative — settlement handles the rest."""
    from sim import instruments
    if qty <= 0 or price <= 0:
        return
    marks = {cid: c.stock_price for cid, c in model.companies.items()}
    equity = instruments.account_equity(inv, marks)
    gross = instruments.gross_stock_exposure(inv, marks)
    init_margin = model.cfg.market.initial_margin
    capacity_usd = equity / init_margin - gross      # remaining gross room
    if capacity_usd <= 0:
        return
    qty = min(qty, capacity_usd / price)
    if qty <= 0:
        return
    order = Order(
        id=model.new_id(), account_id=inv.id, instrument_id=instrument_id,
        side=Side.SELL, kind=OrderKind.LIMIT, qty=qty, price=price,
        ts=model.clock.calendar.day,
    )
    model.exchange.post_order(order, model)


def _pick_tickers(model: "Market", inv: Investor, n: int) -> list:
    cos = [c for c in model.companies.values() if c.is_public]
    if not cos:
        return []
    n = min(n, len(cos))
    return list(model.np_rng.choice(cos, size=n, replace=False))


# ----------------------------------------------------------------- archetypes

def _trade_value(inv: Investor, model: "Market") -> None:
    """Buy below fundamental, sell above. Fundamental = book value per share."""
    margin = inv.params.get("margin_of_safety", 0.15)
    size_pct = inv.params.get("size_pct", 0.02)
    for co in _pick_tickers(model, inv, 5):
        if co.shares_outstanding <= 0:
            continue
        bvps = co.books.reported.balance.equity / co.shares_outstanding
        if bvps <= 0:
            continue
        ref = co.stock_price if co.stock_price > 0 else bvps
        if ref < bvps * (1 - margin):
            qty = (inv.cash * size_pct) / ref
            _post_limit(model, inv, co.id, Side.BUY, qty, ref * 1.005)
        elif ref > bvps * (1 + margin):
            held = inv.holdings.get(co.id, 0.0)
            if held > 0:
                _post_limit(model, inv, co.id, Side.SELL, held * size_pct * 10, ref * 0.995)


def _trade_momentum(inv: Investor, model: "Market") -> None:
    """Buy on positive recent return, sell on negative."""
    lookback = int(inv.params.get("lookback", 20))
    thresh = inv.params.get("threshold", 0.03)
    size_pct = inv.params.get("size_pct", 0.02)
    shorted_this_tick = False
    for co in _pick_tickers(model, inv, 5):
        book = model.exchange.books.get(co.id)
        if book is None or len(book.recent_prices) < lookback + 1:
            continue
        prices = list(book.recent_prices)
        ret = (prices[-1] - prices[-lookback]) / max(prices[-lookback], 1e-6)
        ref = co.stock_price
        if ret > thresh:
            qty = (inv.cash * size_pct) / max(ref, 1e-6)
            # buying covers any short first, then goes long
            _post_limit(model, inv, co.id, Side.BUY, qty, ref * 1.01)
        elif ret < -thresh and not shorted_this_tick:
            # strong downtrend → take a NET SHORT view: the sell liquidates
            # whatever is held and leans short past it (margin-capped). At most
            # one fresh short per tick so a single bad day can't stack 5x
            # leverage off the same pre-trade equity snapshot.
            held = max(0.0, inv.holdings.get(co.id, 0.0))
            target = (inv.cash * size_pct) / max(ref, 1e-6)
            _post_short(model, inv, co.id, target + held, ref * 0.99)
            shorted_this_tick = True


def _trade_panic(inv: Investor, model: "Market") -> None:
    """Overreact: panic-sell on drawdowns, chase on rallies."""
    drawdown = inv.params.get("panic_drawdown", 0.08)
    size_pct = inv.params.get("size_pct", 0.05)        # bigger / louder
    for co in _pick_tickers(model, inv, 4):
        book = model.exchange.books.get(co.id)
        if book is None or len(book.recent_prices) < 10:
            continue
        prices = list(book.recent_prices)[-10:]
        recent_high = max(prices)
        recent_low = min(prices)
        ref = co.stock_price
        if recent_high > 0 and (recent_high - ref) / recent_high > drawdown:
            held = inv.holdings.get(co.id, 0.0)
            if held > 0:
                _post_limit(model, inv, co.id, Side.SELL, held * size_pct, ref * 0.97)
        elif recent_low > 0 and (ref - recent_low) / recent_low > drawdown:
            qty = (inv.cash * size_pct) / max(ref, 1e-6)
            _post_limit(model, inv, co.id, Side.BUY, qty, ref * 1.03)


def _trade_passive(inv: Investor, model: "Market") -> None:
    """Schedule-based broad buying. Stabilizing ballast."""
    cadence = int(inv.params.get("cadence_days", 5))
    if model.clock.calendar.day % cadence != 0:
        return
    spend_per_co = inv.cash * inv.params.get("size_pct", 0.005)
    tickers = [c for c in model.companies.values() if c.is_public]
    for co in tickers:
        ref = co.stock_price
        if ref <= 0:
            continue
        qty = spend_per_co / ref
        _post_limit(model, inv, co.id, Side.BUY, qty, ref * 1.005)


def _trade_contrarian(inv: Investor, model: "Market") -> None:
    """Opposite of panic: buy steep drops, sell steep rallies."""
    move = inv.params.get("move_threshold", 0.10)
    size_pct = inv.params.get("size_pct", 0.02)
    for co in _pick_tickers(model, inv, 4):
        book = model.exchange.books.get(co.id)
        if book is None or len(book.recent_prices) < 10:
            continue
        prices = list(book.recent_prices)[-10:]
        recent_high = max(prices)
        recent_low = min(prices)
        ref = co.stock_price
        if recent_high > 0 and (recent_high - ref) / recent_high > move:
            qty = (inv.cash * size_pct) / max(ref, 1e-6)
            _post_limit(model, inv, co.id, Side.BUY, qty, ref * 1.005)
        elif recent_low > 0 and (ref - recent_low) / recent_low > move:
            held = inv.holdings.get(co.id, 0.0)
            if held > 0:
                _post_limit(model, inv, co.id, Side.SELL, held * size_pct * 10, ref * 0.995)


def _trade_market_maker(inv: Investor, model: "Market") -> None:
    """Quote both sides around the prevailing price, earn the spread."""
    spread = inv.params.get("spread", 0.005)
    size = inv.params.get("size", 100.0)
    for co in _pick_tickers(model, inv, 6):
        ref = co.stock_price
        if ref <= 0:
            continue
        bid = ref * (1 - spread)
        ask = ref * (1 + spread)
        if inv.cash >= bid * size:
            _post_limit(model, inv, co.id, Side.BUY, size, bid)
        held = inv.holdings.get(co.id, 0.0)
        if held >= size:
            _post_limit(model, inv, co.id, Side.SELL, size, ask)
