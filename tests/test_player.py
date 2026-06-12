"""M8 — the player as a first-class margin account.

The player reuses `MarginAccount`, so settlement, borrow fees, option expiry,
and the forced-liquidation cascade all apply with zero special-casing. These
tests pin that down: orders execute against the same books everyone else uses,
net worth marks options at CRR fair value, and over-leverage leads to ruin.
"""
import math

from config import Config
from sim.exchange import Order, OrderKind, Side
from sim.model import Market
from sim import instruments


def _fresh(seed: int = 0) -> Market:
    cfg = Config()
    cfg.rng_seed = seed
    return Market(cfg)


def _real_counterparty(model: Market) -> int:
    """An existing investor id — settlement skips trades whose counterparty is
    not a registered account, so resting liquidity must be owned by one."""
    return next(iter(model.investors))


def _rest_ask(model: Market, instrument_id: int, qty: float, price: float,
              owner_id: int | None = None) -> None:
    """Drop a resting sell order straight onto a book so the player can lift it."""
    book = model.exchange.book_for(instrument_id)
    book._insert_limit(Order(
        id=model.new_id(),
        account_id=owner_id if owner_id is not None else _real_counterparty(model),
        instrument_id=instrument_id,
        side=Side.SELL,
        kind=OrderKind.LIMIT,
        qty=qty,
        price=price,
        ts=0,
    ))


def _rest_bid(model: Market, instrument_id: int, qty: float, price: float,
              owner_id: int | None = None) -> None:
    book = model.exchange.book_for(instrument_id)
    book._insert_limit(Order(
        id=model.new_id(),
        account_id=owner_id if owner_id is not None else _real_counterparty(model),
        instrument_id=instrument_id,
        side=Side.BUY,
        kind=OrderKind.LIMIT,
        qty=qty,
        price=price,
        ts=0,
    ))


# ----------------------------------------------------------- registration

def test_player_starts_with_configured_capital():
    m = _fresh()
    p = m.attach_player()
    assert m.player is p
    assert p.cash == m.cfg.player.starting_capital
    assert p.starting_capital == m.cfg.player.starting_capital
    assert not p.ruined
    assert p.holdings == {}


def test_attach_player_honours_explicit_capital():
    m = _fresh()
    p = m.attach_player(starting_capital=50_000.0)
    assert p.cash == 50_000.0


def test_player_account_is_found_by_settlement():
    m = _fresh()
    p = m.attach_player()
    from sim.exchange import _find_account
    assert _find_account(m, p.account.owner_id) is p.account


# ----------------------------------------------------------- order API

def test_buy_executes_against_resting_ask():
    m = _fresh()
    p = m.attach_player()
    cid = next(iter(m.companies))
    _rest_ask(m, cid, qty=100.0, price=10.0)
    cash0 = p.cash
    p.buy(cid, qty=100.0, limit=10.0)
    p.submit_orders(m)
    assert p.holdings.get(cid) == 100.0
    assert p.cash == cash0 - 1000.0


def test_sell_past_inventory_opens_a_short():
    m = _fresh()
    p = m.attach_player()
    cid = next(iter(m.companies))
    _rest_bid(m, cid, qty=50.0, price=20.0)
    cash0 = p.cash
    p.short(cid, qty=50.0, limit=20.0)
    p.submit_orders(m)
    assert p.holdings.get(cid) == -50.0          # signed: short position
    assert p.cash == cash0 + 1000.0              # short sale credits cash


def test_pending_intents_can_be_cancelled():
    m = _fresh()
    p = m.attach_player()
    cid = next(iter(m.companies))
    p.buy(cid, qty=10.0, limit=5.0)
    p.cancel_pending()
    p.submit_orders(m)
    assert p.holdings.get(cid, 0.0) == 0.0


def test_nonpositive_qty_is_ignored():
    m = _fresh()
    p = m.attach_player()
    cid = next(iter(m.companies))
    p.buy(cid, qty=0.0, limit=5.0)
    p.sell(cid, qty=-3.0, limit=5.0)
    assert p._pending == []


# ----------------------------------------------------------- options

def test_player_buys_option_from_arb_desk():
    m = _fresh()
    p = m.attach_player()
    instruments.arb_quote_options(m)             # desk posts two-sided quotes
    oid = next(iter(m.options))
    cash0 = p.cash
    # lift the desk's ask generously so we cross it
    fair = instruments.option_fair_value(m, m.options[oid]) * m.options[oid].multiplier
    p.buy_option(oid, qty=1.0, limit=fair * 2)
    p.submit_orders(m)
    assert p.option_holdings.get(oid) == 1.0
    assert p.cash < cash0


def test_net_worth_includes_option_positions():
    m = _fresh()
    p = m.attach_player()
    oid, opt = next(iter(m.options.items()))
    p.account.option_holdings[oid] = 2.0
    fair = instruments.option_fair_value(m, opt) * opt.multiplier
    nw = p.net_worth(m)
    assert math.isclose(nw, p.cash + 2.0 * fair, rel_tol=1e-9)


# ----------------------------------------------------------- net worth + ruin

def test_net_worth_marks_signed_stock():
    m = _fresh()
    p = m.attach_player()
    cid, co = next(iter(m.companies.items()))
    p.account.holdings[cid] = 10.0
    nw = p.net_worth(m)
    assert math.isclose(nw, p.cash + 10.0 * co.stock_price, rel_tol=1e-9)


def test_record_net_worth_appends_to_curve():
    m = _fresh()
    p = m.attach_player()
    assert p.net_worth_curve == []
    p.record_net_worth(m)
    assert len(p.net_worth_curve) == 1
    day, nw = p.net_worth_curve[0]
    assert day == m.clock.calendar.day
    assert nw == p.net_worth(m)


def test_player_is_flagged_ruined_when_net_worth_hits_zero():
    m = _fresh()
    p = m.attach_player(starting_capital=1000.0)
    # wipe the account out
    p.account.cash = 0.0
    p.record_net_worth(m)
    assert p.ruined


def test_ruined_player_cannot_trade():
    m = _fresh()
    p = m.attach_player()
    p.ruined = True
    cid = next(iter(m.companies))
    p.buy(cid, qty=100.0, limit=10.0)
    assert p._pending == []                       # queue refused
    _rest_ask(m, cid, qty=100.0, price=10.0)
    p.submit_orders(m)
    assert p.holdings.get(cid, 0.0) == 0.0


def test_overleveraged_player_is_caught_by_the_cascade():
    m = _fresh()
    p = m.attach_player(starting_capital=10_000.0)
    cid, co = next(iter(m.companies.items()))
    price = co.stock_price
    # build a huge short on margin, then leave a thin offer that reprices the
    # tape against the player so equity falls below maintenance.
    p.account.holdings[cid] = -5000.0
    p.account.cash = 10_000.0 + 5000.0 * price
    marks = {c.id: c.stock_price for c in m.companies.values()}
    assert instruments.is_breached(
        p.account, marks, m.cfg.market.maintenance_margin)
    # offer liquidity for the forced buy-to-cover and run the cascade
    _rest_ask(m, cid, qty=10_000.0, price=price * 1.5)
    instruments.run_cascade(m)
    # the cascade reduced the short toward solvency
    assert p.account.holdings[cid] > -5000.0


# ----------------------------------------------------------- live integration

def test_player_survives_a_passive_run_and_records_a_curve():
    m = _fresh()
    p = m.attach_player()
    for _ in range(40):
        m.step()
    assert len(p.net_worth_curve) == 40
    assert all(math.isfinite(nw) for _, nw in p.net_worth_curve)
    # a do-nothing player neither trades nor goes broke
    assert not p.ruined
    assert math.isclose(p.cash, m.cfg.player.starting_capital, rel_tol=1e-9)


def test_player_can_trade_inside_the_live_loop():
    m = _fresh()
    p = m.attach_player()
    cid = next(iter(m.companies))
    p.buy(cid, qty=10.0)                           # market order, no limit
    m.step()
    # the market order either filled (position up, cash down) or found no
    # liquidity; either way the pending queue is drained and state is finite.
    assert p._pending == []
    assert math.isfinite(p.cash)
