"""Company entity + production.

A company holds real books (and reported, which aliases real in v1), and
runs one day of production each tick:

  unit_cost = variable_cost + Σ input_intensity[s] * supplier_avg_price[s]
  produce capacity units → inventory_units += capacity
                          → COGS = capacity * unit_cost (paid in cash)
                          → supplier sectors' intermediate_demand += what we paid
  pay daily opex and interest

Revenue lands later in the tick via `World.clear_markets`.

Identity is `id`. Manager/owner are stored as ids, not object refs, so M&A
(v2) can rewire ownership without restructuring.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from sim.books import BooksPair, BalanceSheet, IncomeStatement

if TYPE_CHECKING:
    from sim.model import Market


class Lifecycle(str, Enum):
    STARTUP = "startup"
    GROWTH = "growth"
    MATURE = "mature"
    DECLINE = "decline"
    DEAD = "dead"


@dataclass
class Company:
    id: int
    name: str
    sectors: list[int]                          # multi-sector ready
    shares_outstanding: float = 0.0
    stock_price: float = 0.0                    # last trade, set by M4 exchange
    is_public: bool = False
    lifecycle: Lifecycle = Lifecycle.MATURE

    # operations
    capacity: float = 0.0                       # units / day
    product_quality: float = 1.0
    price: float = 10.0                         # $ per unit
    inventory_units: float = 0.0
    inventory_value: float = 0.0                # avg-cost valuation (USD)
    variable_cost_per_unit: float = 1.0         # labor + overhead per unit
    fixed_opex_per_day: float = 0.0             # daily SG&A
    debt_rate_yr: float = 0.05                  # annual interest on debt
    market_share: dict[int, float] = field(default_factory=dict)

    # latest quarterly EPS surprise vs consensus (M9). Published by the
    # earnings module as a read-only signal for the UI / future archetypes.
    last_earnings_surprise: float = 0.0

    # real vs reported split present from v1
    books: BooksPair = field(default_factory=BooksPair)

    manager_id: int | None = None
    owner_id: int | None = None                 # private until IPO

    # VOID LEDGER (§4.3): the faction this company's economy belongs to. The
    # MARKET sim never reads this — it is set and consumed entirely by the
    # game layer (game/world.py), so the sim stays decoupled and standalone.
    faction_id: int | None = None

    @property
    def market_cap(self) -> float:
        return self.stock_price * self.shares_outstanding

    @property
    def primary_sector(self) -> int:
        return self.sectors[0]

    # ------------------------------------------------------------ tick
    def produce(self, model: "Market") -> None:
        """Run one day of production. Called per tick after `world.step`."""
        if self.lifecycle == Lifecycle.DEAD:
            return
        sector = model.world.sector(self.primary_sector)
        bal = self.books.real.balance
        inc = self.books.real.income

        units = self.capacity

        # --- COGS: input cost from supplier sectors + variable cost
        input_cost_per_unit = 0.0
        for sup_id, intensity in sector.input_intensity.items():
            sup = model.world.sector(sup_id)
            input_cost_per_unit += intensity * sup.avg_unit_price
        unit_cost = input_cost_per_unit + self.variable_cost_per_unit
        production_cost = units * unit_cost
        # Pay for production now (cash out) and CAPITALIZE it into inventory.
        # COGS is recognized later, in `world.clear_markets`, when the units
        # actually SELL — so the income statement matches cost to revenue
        # instead of expensing unsold output and showing phantom losses.
        # Equity is preserved: cash falls but inventory (an asset) rises by the
        # same amount.
        bal.cash -= production_cost
        self.inventory_units += units
        self.inventory_value += production_cost
        bal.inventory = self.inventory_value

        # generate intermediate demand on supplier sectors (cost-shock channel)
        for sup_id, intensity in sector.input_intensity.items():
            sup = model.world.sector(sup_id)
            sup.intermediate_demand += intensity * units * sup.avg_unit_price

        # --- opex
        inc.opex += self.fixed_opex_per_day
        bal.cash -= self.fixed_opex_per_day

        # --- interest on debt, daily. Cost of debt tracks the central bank's
        # policy rate plus a credit spread, so rate hikes raise interest
        # expense economy-wide (the macro → corporate feedback channel, M7).
        eff_rate = model.macro.rate + model.cfg.macro.credit_spread_yr
        daily_interest = bal.debt * eff_rate / model.cfg.clock.days_per_year
        inc.interest += daily_interest
        bal.cash -= daily_interest

    # ------------------------------------------------------------ quarter
    def close_quarter(self) -> "IncomeStatement":
        """Snapshot quarterly income statement, then reset for next quarter."""
        snap = IncomeStatement(
            revenue=self.books.real.income.revenue,
            cogs=self.books.real.income.cogs,
            opex=self.books.real.income.opex,
            interest=self.books.real.income.interest,
        )
        # retain net income as cash already; just reset the running totals
        self.books.real.income = IncomeStatement()
        # In v1 reported is the same object as real; that means reported income
        # was reset too. Fraud (v2) will distort the snapshot before resetting.
        self.books.reported.income = self.books.real.income
        return snap
