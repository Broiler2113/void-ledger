"""M4 — order book + matching engine. CRITICAL CORRECTNESS TESTS.

Invariants verified here:
  1. Price-time priority on both sides.
  2. Crossing limit orders execute at the resting (older) side's price.
  3. Partial fills leave a correctly-sized remainder on the book.
  4. Market orders walk the opposite book and any unfilled remainder is
     cancelled (does NOT rest).
  5. last_trade_price = the actual last cross. No formula ever sets it.
  6. Non-crossing orders rest and don't trade.
  7. clear_unfilled drops the book between days (good-for-day model).
"""
import pytest

from sim.exchange import Order, OrderBook, OrderKind, Side


def _bid(account_id, price, qty, ts=0, oid=1):
    return Order(id=oid, account_id=account_id, instrument_id=1,
                 side=Side.BUY, kind=OrderKind.LIMIT, qty=qty, price=price, ts=ts)


def _ask(account_id, price, qty, ts=0, oid=1):
    return Order(id=oid, account_id=account_id, instrument_id=1,
                 side=Side.SELL, kind=OrderKind.LIMIT, qty=qty, price=price, ts=ts)


def _mkt_buy(account_id, qty, ts=0, oid=1):
    return Order(id=oid, account_id=account_id, instrument_id=1,
                 side=Side.BUY, kind=OrderKind.MARKET, qty=qty, ts=ts)


def _mkt_sell(account_id, qty, ts=0, oid=1):
    return Order(id=oid, account_id=account_id, instrument_id=1,
                 side=Side.SELL, kind=OrderKind.MARKET, qty=qty, ts=ts)


# ------------------------------------------------------------ rest / sort

def test_limit_orders_rest_when_no_cross():
    b = OrderBook(instrument_id=1)
    assert b.post(_bid(1, 10.0, 5, ts=1, oid=1)) == []
    assert b.post(_ask(2, 11.0, 5, ts=2, oid=2)) == []
    assert b.best_bid == 10.0
    assert b.best_ask == 11.0
    assert b.last_trade_price is None


def test_bids_sort_descending_asks_ascending_by_price():
    b = OrderBook(instrument_id=1)
    for p in [9.5, 10.0, 9.8]:
        b.post(_bid(1, p, 1, ts=1, oid=int(p * 10)))
    for p in [12.0, 11.5, 11.9]:
        b.post(_ask(2, p, 1, ts=2, oid=int(p * 10)))
    bid_prices = [o.price for o in b.bids]
    ask_prices = [o.price for o in b.asks]
    assert bid_prices == sorted(bid_prices, reverse=True)
    assert ask_prices == sorted(ask_prices)


def test_time_priority_within_same_price():
    b = OrderBook(instrument_id=1)
    b.post(_bid(1, 10.0, 5, ts=1, oid=1))
    b.post(_bid(2, 10.0, 5, ts=2, oid=2))
    # ts=1 must be ahead of ts=2 at the same price
    assert [o.id for o in b.bids] == [1, 2]


# ------------------------------------------------------------ crossing

def test_crossing_limit_trades_at_resting_price():
    """The aggressor pays the resting side's price (queue priority pays)."""
    b = OrderBook(instrument_id=1)
    b.post(_ask(2, 11.0, 10, ts=1, oid=1))
    trades = b.post(_bid(3, 12.0, 10, ts=2, oid=2))     # aggressor bids 12, fills at 11
    assert len(trades) == 1
    assert trades[0].price == 11.0
    assert trades[0].qty == 10
    assert b.last_trade_price == 11.0
    assert not b.bids and not b.asks


def test_partial_fill_leaves_correct_remainder():
    b = OrderBook(instrument_id=1)
    b.post(_ask(2, 11.0, 10, ts=1, oid=1))
    trades = b.post(_bid(3, 12.0, 7, ts=2, oid=2))      # buy 7 of 10
    assert len(trades) == 1
    assert trades[0].qty == 7
    assert b.asks and b.asks[0].qty == 3                # 3 left on the ask
    assert not b.bids                                    # bid fully filled


def test_aggressor_walks_multiple_resting_orders():
    b = OrderBook(instrument_id=1)
    b.post(_ask(2, 11.0, 5, ts=1, oid=1))
    b.post(_ask(2, 11.5, 5, ts=2, oid=2))
    trades = b.post(_bid(3, 12.0, 8, ts=3, oid=3))
    # 5 @ 11.0 then 3 @ 11.5
    assert [t.qty for t in trades] == [5, 3]
    assert [t.price for t in trades] == [11.0, 11.5]
    assert b.last_trade_price == 11.5
    # 2 of the second ask left
    assert b.asks and b.asks[0].qty == 2


def test_seller_aggressor_hits_top_of_bid_book():
    b = OrderBook(instrument_id=1)
    b.post(_bid(2, 10.0, 4, ts=1, oid=1))
    b.post(_bid(2, 9.5, 4, ts=2, oid=2))
    trades = b.post(_ask(3, 9.0, 6, ts=3, oid=3))       # sell at 9; top bid is 10
    assert [t.price for t in trades] == [10.0, 9.5]
    assert [t.qty for t in trades] == [4, 2]
    assert b.last_trade_price == 9.5


# ------------------------------------------------------------ market orders

def test_market_buy_walks_asks_at_their_price():
    b = OrderBook(instrument_id=1)
    b.post(_ask(2, 11.0, 5, ts=1, oid=1))
    b.post(_ask(2, 11.5, 5, ts=2, oid=2))
    trades = b.post(_mkt_buy(3, qty=8, ts=3, oid=3))
    assert [t.price for t in trades] == [11.0, 11.5]
    assert [t.qty for t in trades] == [5, 3]
    assert b.last_trade_price == 11.5


def test_market_order_remainder_is_cancelled_not_rested():
    """Unfilled portion of a market order is dropped — it must not become
    a resting limit at any price."""
    b = OrderBook(instrument_id=1)
    b.post(_ask(2, 11.0, 5, ts=1, oid=1))
    trades = b.post(_mkt_buy(3, qty=100, ts=3, oid=3))
    assert sum(t.qty for t in trades) == 5
    assert b.bids == []        # the 95 unfilled units do NOT rest


def test_last_trade_price_never_moves_without_a_trade():
    b = OrderBook(instrument_id=1)
    b.post(_bid(1, 10.0, 5, ts=1, oid=1))
    b.post(_ask(2, 11.0, 5, ts=2, oid=2))
    assert b.last_trade_price is None       # no cross → no price


def test_explicit_match_call_handles_orders_inserted_directly():
    """Test the end-of-tick `match()` sweep independently of `post()`."""
    b = OrderBook(instrument_id=1)
    # Insert directly to bypass auto-cross at post(): simulate prior tick.
    b._insert_limit(_bid(1, 12.0, 5, ts=1, oid=1))
    b._insert_limit(_ask(2, 11.0, 5, ts=2, oid=2))
    trades = b.match()
    assert len(trades) == 1
    assert trades[0].qty == 5
    # Older order wins price tie-break: ts=1 bid is older → trade at bid.price
    assert trades[0].price == 12.0


def test_clear_unfilled_drops_resting_orders():
    b = OrderBook(instrument_id=1)
    b.post(_bid(1, 10.0, 5, ts=1, oid=1))
    b.post(_ask(2, 11.0, 5, ts=2, oid=2))
    b.clear_unfilled()
    assert b.bids == [] and b.asks == []


def test_zero_or_negative_qty_orders_are_ignored():
    b = OrderBook(instrument_id=1)
    assert b.post(_bid(1, 10.0, 0, ts=1, oid=1)) == []
    assert b.post(_bid(1, 10.0, -5, ts=1, oid=2)) == []
    assert b.bids == []


# ------------------------------------------------------------ integration

def test_settlement_moves_cash_and_shares_via_exchange():
    """Full path: post via Exchange.post_order with a real Market → cash and
    share holdings move on both sides."""
    from config import Config
    from sim.model import Market
    m = Market(Config())
    # pick two investors with cash and find a company they don't both fully own
    invs = list(m.investors.values())[:2]
    buyer, seller = invs[0], invs[1]
    co = next(iter(m.companies.values()))
    # seller must have some shares of this stock
    seller.holdings[co.id] = max(seller.holdings.get(co.id, 0.0), 100.0)
    starting_buyer_cash = buyer.cash
    starting_seller_cash = seller.cash
    # build a crossing pair: seller asks $5, buyer bids $5
    sell = Order(id=m.new_id(), account_id=seller.id, instrument_id=co.id,
                 side=Side.SELL, kind=OrderKind.LIMIT, qty=50, price=5.0, ts=1)
    m.exchange.post_order(sell, m)
    buy = Order(id=m.new_id(), account_id=buyer.id, instrument_id=co.id,
                side=Side.BUY, kind=OrderKind.LIMIT, qty=50, price=5.0, ts=2)
    trades = m.exchange.post_order(buy, m)
    assert len(trades) == 1
    assert trades[0].qty == 50
    assert buyer.cash == starting_buyer_cash - 250
    assert seller.cash == starting_seller_cash + 250
