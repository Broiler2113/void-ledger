"""M6 — margin math + forced-liquidation cascade. CRITICAL CORRECTNESS TESTS.

The cascade is the built-in crash amplifier (TDD §11): a breached account
dumps into resting liquidity, the fills move the price, and the next account
can be dragged under. These tests pin down:

  1. Equity / gross / breach math on signed (long + short) books.
  2. A healthy unleveraged long NEVER breaches.
  3. A leveraged long and a losing short DO breach.
  4. Forced liquidation reduces the offending position and prints trades.
  5. The cascade terminates when the book is dry (no infinite loop).
  6. Cash + shares are conserved across counterparties during liquidation.
  7. Borrow fees bleed short-sellers' cash daily.
"""
import pytest

from config import Config
from sim import instruments
from sim.exchange import Order, OrderBook, OrderKind, Side
from sim.instruments import (
    MarginAccount, account_equity, gross_stock_exposure, is_breached,
)
from sim.model import Market


def _fresh(seed: int = 0) -> Market:
    cfg = Config()
    cfg.rng_seed = seed
    return Market(cfg)


# ----------------------------------------------------------- account math

def test_equity_and_gross_on_a_long_book():
    acct = MarginAccount(owner_id=1, cash=1000.0, holdings={10: 100.0})
    marks = {10: 5.0}
    assert account_equity(acct, marks) == 1000.0 + 500.0
    assert gross_stock_exposure(acct, marks) == 500.0


def test_short_position_subtracts_equity_as_price_rises():
    # shorted 100 @ $5 → received $500 cash, holdings -100
    acct = MarginAccount(owner_id=1, cash=1500.0, holdings={10: -100.0})
    # price rises to $8: equity = 1500 - 100*8 = 700; gross = 800
    marks = {10: 8.0}
    assert account_equity(acct, marks) == 700.0
    assert gross_stock_exposure(acct, marks) == 800.0


def test_unleveraged_long_never_breaches():
    acct = MarginAccount(owner_id=1, cash=0.0, holdings={10: 100.0})
    marks = {10: 5.0}
    # equity 500, gross 500, requirement 0.25*500=125 → safe
    assert not is_breached(acct, marks, 0.25)


def test_leveraged_long_breaches_when_equity_thin():
    # bought $1000 of stock with only $100 of own cash (borrowed $900)
    acct = MarginAccount(owner_id=1, cash=-900.0, holdings={10: 200.0})
    marks = {10: 5.0}     # gross 1000, equity = -900 + 1000 = 100
    # requirement 0.25*1000 = 250 > equity 100 → breach
    assert is_breached(acct, marks, 0.25)


def test_losing_short_breaches():
    acct = MarginAccount(owner_id=1, cash=600.0, holdings={10: -100.0})
    marks = {10: 5.5}    # equity = 600 - 550 = 50; gross 550; req 137.5 → breach
    assert is_breached(acct, marks, 0.25)


def test_empty_book_cannot_breach():
    acct = MarginAccount(owner_id=1, cash=-1000.0, holdings={})
    assert not is_breached(acct, {}, 0.25)


# ----------------------------------------------------------- the cascade

def _rest_bid(book: OrderBook, account_id: int, price: float, qty: float, ts=0):
    book._insert_limit(Order(id=999, account_id=account_id, instrument_id=book.instrument_id,
                             side=Side.BUY, kind=OrderKind.LIMIT, qty=qty, price=price, ts=ts))


def test_forced_liquidation_reduces_position_and_prints_trades():
    m = _fresh()
    co = next(iter(m.companies.values()))
    # craft a breached, leveraged long investor
    inv = next(iter(m.investors.values()))
    inv.cash = -1000.0
    inv.holdings = {co.id: 400.0}
    co.stock_price = 5.0          # gross 2000, equity 1000, req 500 → safe? check
    # make it breach: req 0.25*2000=500, equity = -1000+2000=1000 → safe.
    # push leverage harder:
    inv.cash = -1700.0            # equity = 300, req 500 → breach
    marks = {co.id: 5.0}
    assert is_breached(inv, marks, m.cfg.market.maintenance_margin)
    # provide a deep resting bid from a counterparty to absorb the dump
    other = list(m.investors.values())[1]
    other.cash = 1_000_000.0
    book = m.exchange.book_for(co.id)
    _rest_bid(book, other.id, price=4.9, qty=10_000)
    pos_before = inv.holdings[co.id]
    trades = instruments.run_cascade(m)
    assert trades, "cascade should have generated forced trades"
    assert inv.holdings[co.id] < pos_before, "long position should shrink"


def test_cascade_terminates_with_no_liquidity():
    """A dry book must not spin forever — the call simply goes unmet."""
    m = _fresh()
    co = next(iter(m.companies.values()))
    inv = next(iter(m.investors.values()))
    inv.cash = -1700.0
    inv.holdings = {co.id: 400.0}
    co.stock_price = 5.0
    # ensure the book is empty (no resting bids)
    m.exchange.book_for(co.id).clear_unfilled()
    trades = instruments.run_cascade(m)        # must return, not hang
    assert trades == []
    # still breached — the margin call could not be met
    assert is_breached(inv, {co.id: 5.0}, m.cfg.market.maintenance_margin)


def test_cascade_conserves_cash_and_shares():
    m = _fresh()
    co = next(iter(m.companies.values()))
    inv = next(iter(m.investors.values()))
    other = list(m.investors.values())[1]
    inv.cash = -1700.0
    inv.holdings = {co.id: 400.0}
    other.cash = 1_000_000.0
    other.holdings = {co.id: 0.0}
    co.stock_price = 5.0
    book = m.exchange.book_for(co.id)
    _rest_bid(book, other.id, price=4.9, qty=10_000)

    cash_before = inv.cash + other.cash
    shares_before = inv.holdings[co.id] + other.holdings.get(co.id, 0.0)
    instruments.run_cascade(m)
    cash_after = inv.cash + other.cash
    shares_after = inv.holdings.get(co.id, 0.0) + other.holdings.get(co.id, 0.0)
    assert cash_after == pytest.approx(cash_before, abs=1e-6)
    assert shares_after == pytest.approx(shares_before, abs=1e-6)


def test_forced_dump_pushes_price_down():
    """Liquidating into resting bids walks DOWN the bid ladder → lower price."""
    m = _fresh()
    co = next(iter(m.companies.values()))
    inv = next(iter(m.investors.values()))
    other = list(m.investors.values())[1]
    inv.cash = -1700.0
    inv.holdings = {co.id: 400.0}
    other.cash = 1_000_000.0
    co.stock_price = 5.0
    book = m.exchange.book_for(co.id)
    # a ladder of bids at descending prices
    _rest_bid(book, other.id, price=4.9, qty=50, ts=1)
    _rest_bid(book, other.id, price=4.5, qty=50, ts=2)
    _rest_bid(book, other.id, price=4.0, qty=10_000, ts=3)
    instruments.run_cascade(m)
    assert co.stock_price < 5.0


# ----------------------------------------------------------- borrow fee

def test_borrow_fee_bleeds_short_cash():
    m = _fresh()
    co = next(iter(m.companies.values()))
    inv = next(iter(m.investors.values()))
    inv.cash = 10_000.0
    inv.holdings = {co.id: -1000.0}     # short 1000 shares
    co.stock_price = 10.0               # short value $10k
    before = inv.cash
    instruments.accrue_borrow_fees(m)
    daily = m.cfg.market.borrow_fee_yr / m.cfg.clock.days_per_year
    assert inv.cash == pytest.approx(before - 10_000.0 * daily)


def test_long_only_pays_no_borrow_fee():
    m = _fresh()
    co = next(iter(m.companies.values()))
    inv = next(iter(m.investors.values()))
    inv.cash = 10_000.0
    inv.holdings = {co.id: 1000.0}
    co.stock_price = 10.0
    before = inv.cash
    instruments.accrue_borrow_fees(m)
    assert inv.cash == before
