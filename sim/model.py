"""Mesa Model — owns the world and drives the tick loop per TDD §4.1.

This module is the single source of the order of operations. Every other
sim module exposes a `step()` that takes `self` (the Market) and is wired in
here. Keeps `sim/` fully decoupled from `ui/`.
"""
from __future__ import annotations
import random
from typing import TYPE_CHECKING

import numpy as np

try:
    from mesa import Model  # type: ignore
except ImportError:                            # allow scaffold import without Mesa installed
    class Model:                               # minimal shim
        def __init__(self, *_, **__): ...

from config import Config, DEFAULT
from sim import earnings, instruments, lifecycle
from sim.clock import Clock
from sim.company import Company
from sim.events import EventBus
from sim.exchange import Exchange
from sim.instruments import MarginAccount, OptionContract
from sim.investor import Investor
from sim.macro import MacroState, CentralBank
from sim.manager import Manager
from sim.world import World

if TYPE_CHECKING:
    from player import Player


class Market(Model):
    """The whole world. Decoupled from UI: instantiable and tickable headless."""

    def __init__(self, cfg: Config | None = None):
        super().__init__()
        self.cfg = cfg or DEFAULT
        self.rng = random.Random(self.cfg.rng_seed)
        self.np_rng = np.random.default_rng(self.cfg.rng_seed)

        self.clock = Clock(self.cfg.clock)
        # registries created before World.bootstrap because bootstrap calls
        # `model.new_id()` to mint sector ids
        self.companies: dict[int, Company] = {}
        self.managers: dict[int, Manager] = {}
        self.investors: dict[int, Investor] = {}
        self.player: "Player | None" = None
        self._next_id = 1

        self.world = World.bootstrap(self)
        self.exchange = Exchange()
        self.macro = MacroState(rate=self.cfg.macro.rate_start,
                                inflation=self.cfg.macro.inflation_target)
        self.central_bank = CentralBank()
        self.events = EventBus()

        # M6 instrument registries: live option chain + the arbitrage desk
        # (a deep-pocketed liquidity provider that anchors option prices to
        # CRR fair value). Created before seeding so settlement can find it.
        self.options: dict[int, OptionContract] = {}
        self.arb_desk = MarginAccount(owner_id=self.new_id(), cash=1e12)

        lifecycle.seed_initial_companies(self)
        # avg_unit_price is computed inside world.step using companies, so do
        # one pass now to set sensible starting values for tick 1.
        self.world._recompute_avg_prices(self)
        lifecycle.seed_initial_investors(self)
        # anchor the macro price index / potential GDP to the bootstrap economy
        self.macro.bootstrap(self)
        # list a starting option chain on the largest names
        instruments.refresh_options(self)

    def new_id(self) -> int:
        v = self._next_id
        self._next_id += 1
        return v

    # ------------------------------------------------------------ player
    def attach_player(self, starting_capital: float | None = None) -> "Player":
        """Create and register the human-controlled account.

        The player is just another `MarginAccount` on the exchange, so once
        attached it is automatically found by `_find_account`, charged borrow
        fees, settled at option expiry, and swept by the forced-liquidation
        cascade — no special-casing anywhere in `sim/`. Imported lazily to keep
        `player.py` (which depends on `sim/`) out of the import cycle.
        """
        from player import Player

        cap = (self.cfg.player.starting_capital
               if starting_capital is None else starting_capital)
        account = MarginAccount(owner_id=self.new_id(), cash=cap)
        self.player = Player(account=account, starting_capital=cap)
        return self.player

    # ------------------------------------------------------------------ tick
    def step(self) -> None:
        """One trading day. Order matches TDD §4.1 step-by-step."""
        self.world.step(self)

        # measure the economy on the freshly-updated prices/demand, then let
        # the central bank review the policy rate BEFORE production so a hike
        # feeds straight into this tick's corporate interest expense.
        self.macro.observe(self)
        self.central_bank.step(self)

        for company in list(self.companies.values()):
            company.produce(self)

        # phase 3: per-sector demand allocation → revenue
        self.world.clear_markets(self)

        for manager in list(self.managers.values()):
            manager.decide(self)

        self.exchange.open(self)

        # arbitrage desk anchors option books to CRR fair value before agents
        # (and the player) trade against them.
        instruments.arb_quote_options(self)

        for investor in list(self.investors.values()):
            investor.trade(self)

        if self.player is not None:
            self.player.submit_orders(self)

        # match_all internally runs the M6 forced-liquidation cascade against
        # the resting book before clearing it.
        self.exchange.match_all(self)

        # post-trade carry + expiry settlement
        instruments.accrue_borrow_fees(self)
        instruments.settle_expiries(self)

        # mark the player's net worth on the freshly-settled marks and flag
        # ruin once equity is wiped out.
        if self.player is not None:
            self.player.record_net_worth(self)

        lifecycle.step(self)

        # quarterly cadence: managers act on the quarter's books FIRST (so
        # they can read income before reset), THEN earnings are reported off
        # those same books, THEN company.close_quarter wipes the income
        # statement, then investors adapt.
        cal = self.clock.tick()
        if cal.is_quarter_end():
            for manager in self.managers.values():
                manager.quarter_close(self)
            earnings.report_quarter(self)
            for company in self.companies.values():
                company.close_quarter()
            for investor in self.investors.values():
                investor.adapt(self)
            # roll the option chain forward onto fresh expiries each quarter
            instruments.refresh_options(self)

        # flush LAST so every event raised this tick — including the
        # quarter-end earnings reports — lands in the same day's news batch.
        self.events.flush()
