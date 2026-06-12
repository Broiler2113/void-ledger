"""Order book + matching engine — CRITICAL PATH (TDD §5.1).

A continuous double-auction limit order book per stock, price-time priority.

INVARIANTS that the rest of the sim depends on:

  1. Price is whatever the last trade cleared at. No formula. If no trade
     happens this tick, `last_trade_price` does not change.
  2. Bids and asks are price-time priority: best price first; ties broken
     by arrival timestamp (earlier wins).
  3. Crossing limit orders match IMMEDIATELY at post time, at the older
     resting order's price. The new aggressor pays / receives the resting
     side's quote — that's the "queue priority pays" semantics.
  4. Market orders execute against the top of the opposite book at post
     time; any unfilled remainder is cancelled (not booked).
  5. Limit orders are good-for-day: after `match_all`, every book's
     unfilled orders are dropped. Investors re-post each tick.

Account-level cash + share updates happen inside `apply_trade` so the
account-level abstraction is in one place. Margin / shorting / options
land in M6 and reuse the same matching primitives — only the account
semantics change.

Rust-port candidate (TDD §11): `OrderBook.post` + `OrderBook.match` are
the hot inner loop. Flagged, not yet optimized.
"""
from __future__ import annotations
import bisect
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sim.model import Market


PRICE_HISTORY_LEN = 252       # roughly one year of daily closes


class Side(str, Enum):
    BUY = "buy"
    SELL = "sell"


class OrderKind(str, Enum):
    LIMIT = "limit"
    MARKET = "market"


@dataclass
class Order:
    id: int
    account_id: int
    instrument_id: int
    side: Side
    kind: OrderKind
    qty: float
    price: float | None = None        # None for market orders
    ts: int = 0                       # tick of arrival, breaks price ties


@dataclass
class Trade:
    instrument_id: int
    price: float
    qty: float
    buyer_id: int
    seller_id: int
    ts: int


# ----------------------------------------------------------------- book

@dataclass
class OrderBook:
    instrument_id: int
    bids: list[Order] = field(default_factory=list)      # best (highest) price first
    asks: list[Order] = field(default_factory=list)      # best (lowest)  price first
    last_trade_price: float | None = None
    recent_prices: deque = field(default_factory=lambda: deque(maxlen=PRICE_HISTORY_LEN))

    # ---------------------------------------------------------- posting
    def post(self, order: Order) -> list[Trade]:
        """Submit an order. Crosses the book immediately; remainder rests."""
        if order.qty <= 0:
            return []
        if order.kind == OrderKind.MARKET:
            return self._execute_market(order)
        trades = self._cross_limit(order)
        if order.qty > 0:
            self._insert_limit(order)
        return trades

    def _insert_limit(self, order: Order) -> None:
        if order.price is None:
            raise ValueError("limit order requires a price")
        if order.side == Side.BUY:
            bisect.insort(self.bids, order, key=lambda o: (-o.price, o.ts))
        else:
            bisect.insort(self.asks, order, key=lambda o: (o.price, o.ts))

    def _cross_limit(self, order: Order) -> list[Trade]:
        """Walk the opposite top of book while the incoming limit crosses."""
        trades: list[Trade] = []
        counter = self.asks if order.side == Side.BUY else self.bids
        while order.qty > 0 and counter:
            cp = counter[0]
            if order.side == Side.BUY and order.price < cp.price:
                break
            if order.side == Side.SELL and order.price > cp.price:
                break
            qty = min(order.qty, cp.qty)
            # price-time priority: trade at the resting side's price (older order wins)
            trade_price = cp.price
            trades.append(Trade(
                instrument_id=self.instrument_id,
                price=trade_price, qty=qty,
                buyer_id=order.account_id if order.side == Side.BUY else cp.account_id,
                seller_id=cp.account_id if order.side == Side.BUY else order.account_id,
                ts=order.ts,
            ))
            self._record_trade(trade_price)
            order.qty -= qty
            cp.qty -= qty
            if cp.qty <= 0:
                counter.pop(0)
        return trades

    def _execute_market(self, order: Order) -> list[Trade]:
        """Market order: walk the opposite side at any price; remainder cancelled."""
        trades: list[Trade] = []
        counter = self.asks if order.side == Side.BUY else self.bids
        while order.qty > 0 and counter:
            cp = counter[0]
            qty = min(order.qty, cp.qty)
            trade_price = cp.price
            trades.append(Trade(
                instrument_id=self.instrument_id,
                price=trade_price, qty=qty,
                buyer_id=order.account_id if order.side == Side.BUY else cp.account_id,
                seller_id=cp.account_id if order.side == Side.BUY else order.account_id,
                ts=order.ts,
            ))
            self._record_trade(trade_price)
            order.qty -= qty
            cp.qty -= qty
            if cp.qty <= 0:
                counter.pop(0)
        # any remainder of the market order is dropped
        return trades

    # ---------------------------------------------------------- match
    def match(self) -> list[Trade]:
        """End-of-tick sweep. Crosses already handled at post; this catches
        edge cases (e.g. if an order was inserted without going through
        `post` in tests)."""
        trades: list[Trade] = []
        while self.bids and self.asks and self.bids[0].price >= self.asks[0].price:
            bid = self.bids[0]
            ask = self.asks[0]
            qty = min(bid.qty, ask.qty)
            trade_price = bid.price if bid.ts <= ask.ts else ask.price
            trades.append(Trade(
                instrument_id=self.instrument_id,
                price=trade_price, qty=qty,
                buyer_id=bid.account_id, seller_id=ask.account_id,
                ts=max(bid.ts, ask.ts),
            ))
            self._record_trade(trade_price)
            bid.qty -= qty
            ask.qty -= qty
            if bid.qty <= 0:
                self.bids.pop(0)
            if ask.qty <= 0:
                self.asks.pop(0)
        return trades

    def _record_trade(self, price: float) -> None:
        self.last_trade_price = price

    def clear_unfilled(self) -> None:
        """Drop all resting orders (good-for-day model)."""
        self.bids.clear()
        self.asks.clear()

    # ---------------------------------------------------------- quotes
    @property
    def best_bid(self) -> float | None:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> float | None:
        return self.asks[0].price if self.asks else None

    @property
    def mid(self) -> float | None:
        bb, ba = self.best_bid, self.best_ask
        if bb is not None and ba is not None:
            return (bb + ba) / 2
        return self.last_trade_price


# ----------------------------------------------------------------- exchange

@dataclass
class Exchange:
    books: dict[int, OrderBook] = field(default_factory=dict)
    _trade_log: list[Trade] = field(default_factory=list)

    def book_for(self, instrument_id: int) -> OrderBook:
        if instrument_id not in self.books:
            self.books[instrument_id] = OrderBook(instrument_id=instrument_id)
        return self.books[instrument_id]

    def post_order(self, order: Order, model: "Market | None" = None) -> list[Trade]:
        """Submit an order to the right book and apply trade settlement.

        `model` is optional so the matching engine itself remains unit-testable
        without a Market. In production every post passes the model so
        account state is updated on each fill.
        """
        book = self.book_for(order.instrument_id)
        trades = book.post(order)
        if model is not None:
            for t in trades:
                _settle_trade(model, t)
        self._trade_log.extend(trades)
        return trades

    def open(self, model: "Market") -> None:
        """Start of trading day. No-op in v1; M6 may add open-auction logic."""
        return

    def _publish_prices(self, model: "Market") -> None:
        """Push each book's last trade into its company's stock_price. Does NOT
        roll history or clear — so it can be called repeatedly during the
        margin cascade as forced fills reprice the tape."""
        for cid, company in model.companies.items():
            book = self.books.get(cid)
            if book is None:
                continue
            if book.last_trade_price is not None:
                company.stock_price = book.last_trade_price

    def match_all(self, model: "Market") -> list[Trade]:
        """End-of-tick sweep → publish prices → run the margin cascade against
        the still-resting liquidity → re-publish → roll history + clear."""
        all_trades: list[Trade] = []
        for book in self.books.values():
            trades = book.match()
            for t in trades:
                _settle_trade(model, t)
            all_trades.extend(trades)
        self._publish_prices(model)

        # M6: forced-liquidation cascade. Breached accounts dump into whatever
        # orders still rest on the books; those fills move prices and can drag
        # the next account under — the crash amplifier (TDD §11).
        from sim import instruments
        all_trades.extend(instruments.run_cascade(model))
        self._publish_prices(model)

        # roll history + drop resting orders (good-for-day) on EVERY book,
        # stocks and options alike.
        for iid, book in self.books.items():
            company = model.companies.get(iid)
            if company is not None:
                book.recent_prices.append(company.stock_price)
            elif book.last_trade_price is not None:
                book.recent_prices.append(book.last_trade_price)
            book.clear_unfilled()
        self._trade_log.extend(all_trades)
        return all_trades


# ----------------------------------------------------------------- settlement

def _settle_trade(model: "Market", trade: Trade) -> None:
    """Move cash and position between the two account_ids on a Trade.

    Cash always flows buyer→seller. The position leg routes by instrument:
    options land in `option_holdings` (writer goes short, taker long), stocks
    in `holdings`. Holdings are SIGNED — a seller of more than they own simply
    goes negative, which is how a short is opened (M6). No special-casing.
    """
    notional = trade.price * trade.qty
    buyer = _find_account(model, trade.buyer_id)
    seller = _find_account(model, trade.seller_id)
    if buyer is None or seller is None:
        return
    buyer.cash -= notional
    seller.cash += notional
    iid = trade.instrument_id
    if getattr(model, "options", None) and iid in model.options:
        buyer.option_holdings[iid] = buyer.option_holdings.get(iid, 0.0) + trade.qty
        seller.option_holdings[iid] = seller.option_holdings.get(iid, 0.0) - trade.qty
    else:
        buyer.holdings[iid] = buyer.holdings.get(iid, 0.0) + trade.qty
        seller.holdings[iid] = seller.holdings.get(iid, 0.0) - trade.qty


def _find_account(model: "Market", account_id: int):
    inv = model.investors.get(account_id)
    if inv is not None:
        return inv
    if model.player is not None and model.player.account.owner_id == account_id:
        return model.player.account
    desk = getattr(model, "arb_desk", None)
    if desk is not None and desk.owner_id == account_id:
        return desk
    return None
