"""M6 — American options: CRR fair value, listing, expiry cash-settlement."""
import math

import pytest

from config import Config
from sim import instruments
from sim.instruments import OptionRight, OptionContract, crr_price
from sim.model import Market


def _fresh(seed: int = 0) -> Market:
    cfg = Config()
    cfg.rng_seed = seed
    return Market(cfg)


# ----------------------------------------------------------- CRR pricer

def test_call_within_arbitrage_bounds():
    """Call price sits between intrinsic and the spot price."""
    spot, strike = 100.0, 90.0
    px = crr_price(spot, strike, rate=0.03, vol=0.3, t_years=1.0,
                   right=OptionRight.CALL)
    intrinsic = spot - strike
    assert intrinsic <= px <= spot


def test_put_within_arbitrage_bounds():
    spot, strike = 90.0, 100.0
    px = crr_price(spot, strike, rate=0.03, vol=0.3, t_years=1.0,
                   right=OptionRight.PUT)
    intrinsic = strike - spot
    assert intrinsic <= px <= strike


def test_higher_vol_raises_premium():
    lo = crr_price(100, 100, 0.03, 0.15, 1.0, OptionRight.CALL)
    hi = crr_price(100, 100, 0.03, 0.45, 1.0, OptionRight.CALL)
    assert hi > lo


def test_zero_time_collapses_to_intrinsic():
    assert crr_price(100, 90, 0.03, 0.3, 0.0, OptionRight.CALL) == pytest.approx(10.0)
    assert crr_price(80, 90, 0.03, 0.3, 0.0, OptionRight.PUT) == pytest.approx(10.0)
    assert crr_price(80, 90, 0.03, 0.3, 0.0, OptionRight.CALL) == pytest.approx(0.0)


def test_american_put_at_least_intrinsic_everywhere():
    """Early exercise guarantees an American put is never worth less than its
    immediate exercise value — even deep in the money."""
    spot, strike = 50.0, 100.0
    px = crr_price(spot, strike, rate=0.08, vol=0.2, t_years=1.0,
                   right=OptionRight.PUT)
    assert px >= strike - spot - 1e-6


def test_deep_itm_call_approaches_discounted_intrinsic():
    spot, strike = 200.0, 50.0
    px = crr_price(spot, strike, 0.03, 0.2, 1.0, OptionRight.CALL)
    # worth at least intrinsic, and not absurdly above spot
    assert spot - strike <= px <= spot


# ----------------------------------------------------------- listing

def test_options_are_listed_at_bootstrap():
    m = _fresh()
    assert m.options, "an option chain should exist from day one"
    # each listed option has its own order book
    for oid, opt in m.options.items():
        assert oid in m.exchange.books
        assert opt.right in (OptionRight.CALL, OptionRight.PUT)


def test_arb_desk_quotes_within_band():
    m = _fresh()
    instruments.arb_quote_options(m)
    band = m.cfg.market.option_arb_band
    for opt in m.options.values():
        book = m.exchange.books[opt.id]
        fair = instruments.option_fair_value(m, opt) * opt.multiplier
        if fair <= 0:
            continue
        # desk posts a bid below and an ask above fair, inside the band
        assert book.best_bid is not None and book.best_ask is not None
        assert book.best_bid == pytest.approx(fair * (1 - band))
        assert book.best_ask == pytest.approx(fair * (1 + band))


# ----------------------------------------------------------- expiry

def test_itm_call_cash_settles_between_long_and_short():
    m = _fresh()
    co = next(iter(m.companies.values()))
    co.stock_price = 120.0
    opt = OptionContract(id=m.new_id(), underlying_id=co.id,
                         right=OptionRight.CALL, strike=100.0,
                         expiry_day=m.clock.calendar.day, multiplier=100.0)
    m.options[opt.id] = opt
    long_inv = next(iter(m.investors.values()))
    short_inv = list(m.investors.values())[1]
    long_inv.option_holdings[opt.id] = 2.0      # long 2 contracts
    short_inv.option_holdings[opt.id] = -2.0     # writer
    lc, sc = long_inv.cash, short_inv.cash

    instruments.settle_expiries(m)

    payoff = (120.0 - 100.0) * 100.0            # $2000 per contract
    assert long_inv.cash == pytest.approx(lc + 2 * payoff)
    assert short_inv.cash == pytest.approx(sc - 2 * payoff)
    # contract delisted and its book removed
    assert opt.id not in m.options
    assert opt.id not in m.exchange.books


def test_otm_option_expires_worthless():
    m = _fresh()
    co = next(iter(m.companies.values()))
    co.stock_price = 80.0
    opt = OptionContract(id=m.new_id(), underlying_id=co.id,
                         right=OptionRight.CALL, strike=100.0,
                         expiry_day=m.clock.calendar.day, multiplier=100.0)
    m.options[opt.id] = opt
    long_inv = next(iter(m.investors.values()))
    long_inv.option_holdings[opt.id] = 5.0
    before = long_inv.cash
    instruments.settle_expiries(m)
    assert long_inv.cash == before               # OTM → zero payoff
    assert opt.id not in m.options
