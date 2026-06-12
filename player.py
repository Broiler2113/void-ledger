"""Player account + agency (M8).

The player is a first-class market account: the same `MarginAccount` every
other participant uses, so settlement, borrow fees, option expiry, and — most
importantly — the forced-liquidation cascade all apply to the player with zero
special-casing. Over-leverage and you WILL get margin-called and can be wiped
out. That ruin risk is the whole point.

This module adds the agency layer on top of that account:

  * an order API (buy / sell / short / cover / option buy & write) that queues
    intents, materialized into real exchange orders each tick;
  * net-worth tracking, including option positions marked at CRR fair value;
  * ruin detection — once net worth hits zero the player is out.

It deliberately holds NO strategy. The player's decisions come from outside
(the TUI in M10, or a test). `sim/` never calls into player logic except the
two hooks the model already owns: `submit_orders` and `record_net_worth`.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sim import instruments
from sim.exchange import Order, OrderKind, Side
from sim.instruments import MarginAccount

if TYPE_CHECKING:
    from sim.model import Market


@dataclass
class OrderIntent:
    """A queued instruction, turned into a real `Order` at submit time so the
    id/timestamp are minted against the tick it actually enters the book."""
    instrument_id: int
    side: Side
    qty: float
    kind: OrderKind = OrderKind.LIMIT
    limit: float | None = None


@dataclass
class Player:
    account: MarginAccount
    starting_capital: float
    net_worth_curve: list[tuple[int, float]] = field(default_factory=list)
    _pending: list[OrderIntent] = field(default_factory=list)
    ruined: bool = False

    # ----------------------------------------------------- convenience
    @property
    def cash(self) -> float:
        return self.account.cash

    @property
    def holdings(self) -> dict[int, float]:
        return self.account.holdings

    @property
    def option_holdings(self) -> dict[int, float]:
        return self.account.option_holdings

    # ----------------------------------------------------- order API
    # Stocks. A `sell` past your inventory simply goes short (signed holdings);
    # `short`/`cover` are explicit aliases for readability. Pass `limit=None`
    # for a market order.
    def buy(self, instrument_id: int, qty: float, limit: float | None = None) -> None:
        self._queue(instrument_id, Side.BUY, qty, limit)

    def sell(self, instrument_id: int, qty: float, limit: float | None = None) -> None:
        self._queue(instrument_id, Side.SELL, qty, limit)

    def short(self, instrument_id: int, qty: float, limit: float | None = None) -> None:
        self._queue(instrument_id, Side.SELL, qty, limit)

    def cover(self, instrument_id: int, qty: float, limit: float | None = None) -> None:
        self._queue(instrument_id, Side.BUY, qty, limit)

    # Options trade on the same machinery, keyed by the contract id.
    def buy_option(self, option_id: int, qty: float, limit: float | None = None) -> None:
        self._queue(option_id, Side.BUY, qty, limit)

    def write_option(self, option_id: int, qty: float, limit: float | None = None) -> None:
        self._queue(option_id, Side.SELL, qty, limit)

    def cancel_pending(self) -> None:
        self._pending.clear()

    def _queue(self, instrument_id: int, side: Side, qty: float,
               limit: float | None) -> None:
        if self.ruined or qty <= 0:
            return
        kind = OrderKind.LIMIT if limit is not None else OrderKind.MARKET
        self._pending.append(OrderIntent(instrument_id, side, qty, kind, limit))

    # ----------------------------------------------------- model hooks
    def submit_orders(self, model: "Market") -> None:
        """Drain queued intents into the exchange for this tick. Called by the
        model after the investors trade, so the player crosses the same resting
        liquidity (including the option arb desk's quotes)."""
        if self.ruined or not self._pending:
            self._pending.clear()
            return
        for intent in self._pending:
            order = Order(
                id=model.new_id(),
                account_id=self.account.owner_id,
                instrument_id=intent.instrument_id,
                side=intent.side,
                kind=intent.kind,
                qty=intent.qty,
                price=intent.limit,
                ts=model.clock.calendar.day,
            )
            model.exchange.post_order(order, model)
        self._pending.clear()

    def net_worth(self, model: "Market") -> float:
        """Cash + signed stock value + option positions at CRR fair value."""
        marks = {cid: c.stock_price for cid, c in model.companies.items()}
        nw = self.account.equity(marks)
        for oid, qty in self.account.option_holdings.items():
            opt = model.options.get(oid)
            if opt is not None:
                nw += qty * instruments.option_fair_value(model, opt) * opt.multiplier
        return nw

    def record_net_worth(self, model: "Market") -> None:
        """Append today's net worth to the equity curve and flag ruin once it
        hits zero. Called by the model each tick after settlement."""
        nw = self.net_worth(model)
        self.net_worth_curve.append((model.clock.calendar.day, nw))
        if not self.ruined and nw <= 0.0:
            self.ruined = True
