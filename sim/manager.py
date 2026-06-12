"""Manager agent — the strongest dial in the sim (TDD §4.4).

Each manager runs one company. Personality is a trait vector sampled at
birth; weights on profit vs survival are derived from traits. Per-tick the
manager makes small adjustments to price, capacity, and R&D spend; at
quarter-end it pays dividends, manages debt, runs buybacks, updates the
firm's lifecycle stage, and hill-climbs its strategy knobs.

v2 hooks (no-ops in v1):
  - `traits.fraud_propensity` is sampled but unused.
  - M&A actions (acquire/sell-division) are reserved by name in the action
    map; v2 fills them in without touching the dispatch.
"""
from __future__ import annotations
import math
from copy import deepcopy
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sim.company import Lifecycle

if TYPE_CHECKING:
    from sim.company import Company
    from sim.model import Market


# ----------------------------------------------------------------- traits

@dataclass
class Traits:
    risk_appetite: float = 0.5    # tolerance for leverage and volatility
    aggression: float = 0.5       # speed of price/capacity moves
    growth_bias: float = 0.5      # R&D and capex over dividends
    prudence: float = 0.5         # cash hoarding, conservative payouts
    fraud_propensity: float = 0.0 # dormant in v1; v2 manager fraud

    @classmethod
    def sample(cls, rng, sigma: float) -> "Traits":
        def clip01(x: float) -> float:
            return max(0.05, min(0.95, x))
        return cls(
            risk_appetite=clip01(rng.normal(0.5, sigma)),
            aggression=clip01(rng.normal(0.5, sigma)),
            growth_bias=clip01(rng.normal(0.5, sigma)),
            prudence=clip01(rng.normal(0.5, sigma)),
            fraud_propensity=clip01(rng.normal(0.1, sigma * 0.5)),
        )


# ----------------------------------------------------------------- manager

@dataclass
class Manager:
    id: int
    company_id: int
    traits: Traits = field(default_factory=Traits)

    # blended utility weights, derived from traits
    w_profit: float = 0.6
    w_survival: float = 0.4

    # continuous strategy knobs — what hill-climb perturbs each quarter
    strategy: dict[str, float] = field(default_factory=dict)
    # snapshot of strategy BEFORE this quarter's perturbation; used to revert
    last_strategy: dict[str, float] | None = None
    last_utility: float | None = None

    # rolling per-quarter revenue snapshot for lifecycle staging
    revenue_history: list[float] = field(default_factory=list)
    # rolling per-quarter EPS prints — the basis for the earnings consensus (M9)
    eps_history: list[float] = field(default_factory=list)

    # ---------------------------------------------------------- init
    @classmethod
    def from_traits(cls, mid: int, company_id: int, traits: Traits) -> "Manager":
        # weights: aggression/risk push toward profit; prudence pulls toward survival
        raw_p = 0.5 + 0.4 * traits.aggression + 0.2 * traits.risk_appetite \
                    - 0.3 * traits.prudence
        raw_s = 1.0 - raw_p
        total = raw_p + raw_s
        w_profit = max(0.1, raw_p) / max(0.2, total)
        w_survival = 1.0 - w_profit
        strategy = {
            "price_target_inv_days": 7.0 - 4.0 * traits.aggression,   # 3..7
            "capacity_target_util":  0.85 + 0.10 * traits.aggression, # 0.85..0.95
            "rd_intensity":          0.02 + 0.06 * traits.growth_bias,
            "dividend_payout":       0.50 * traits.prudence,
            "debt_target_ratio":     0.30 + 0.60 * traits.risk_appetite,
            "buyback_cushion_qtrs":  4.0 + 8.0 * (1.0 - traits.prudence),
        }
        return cls(id=mid, company_id=company_id, traits=traits,
                   w_profit=w_profit, w_survival=w_survival, strategy=strategy)

    # ---------------------------------------------------------- per-tick
    def decide(self, model: "Market") -> None:
        co = model.companies[self.company_id]
        if co.lifecycle == Lifecycle.DEAD:
            return
        self._adjust_price(model, co)
        self._adjust_capacity(model, co)
        self._spend_rd(model, co)

    def _adjust_price(self, model: "Market", co: "Company") -> None:
        """Move price toward a target inventory-days level.

        Oversupplied (inventory_days high) → cut price. Undersupplied → raise.
        Aggressive managers move faster (smaller adjustment dead-zone).
        Floor at variable_cost * 1.1; cap at 100x to keep things finite.
        """
        recent_units_sold = max(co.market_share.get(co.primary_sector, 0.0)
                                * model.world.sector(co.primary_sector).total_demand
                                / max(co.price, 1e-6),
                                1.0)
        inv_days = co.inventory_units / recent_units_sold
        target = self.strategy["price_target_inv_days"]
        step = 0.002 + 0.006 * self.traits.aggression       # 0.2%..0.8% / tick
        if inv_days > target * 1.5:
            co.price *= (1 - step)
        elif inv_days < target * 0.5:
            co.price *= (1 + step)
        floor = co.variable_cost_per_unit * 1.1
        co.price = max(floor, min(co.price, 1000.0))

    def _adjust_capacity(self, model: "Market", co: "Company") -> None:
        """Glacial capacity changes — much slower than price moves.

        Expanding capacity consumes cash (turns into PPE). Cutting capacity
        releases nothing in v1; depreciation isn't modeled.
        """
        share = co.market_share.get(co.primary_sector, 0.0)
        sector_demand = model.world.sector(co.primary_sector).total_demand
        target_units = (share * sector_demand) / max(co.price, 1e-6)
        target_util = self.strategy["capacity_target_util"]
        if co.capacity <= 0:
            return
        util = target_units / co.capacity
        bal = co.books.real.balance
        if util > target_util + 0.10 and bal.cash > 1_000_000:
            # expand 0.1% of capacity, cost = 1000/unit (PPE)
            delta = co.capacity * 0.001
            cost = delta * 1000.0
            if bal.cash >= cost:
                co.capacity += delta
                bal.cash -= cost
                bal.ppe += cost
        elif util < target_util - 0.20:
            co.capacity *= (1 - 0.0005)                     # 0.05% trim / tick

    def _spend_rd(self, model: "Market", co: "Company") -> None:
        """Daily R&D outlay, drawn from current revenue run-rate.

        Adds to sector.rd_accumulated — that's what eventually fires niche
        birth (M5 wires the actual sector spawn).
        """
        recent_revenue_per_day = co.books.real.income.revenue \
            / max(model.clock.calendar.day % model.cfg.clock.days_per_quarter + 1, 1)
        rd_today = recent_revenue_per_day * self.strategy["rd_intensity"]
        bal = co.books.real.balance
        if rd_today <= 0 or bal.cash < rd_today:
            return
        bal.cash -= rd_today
        co.books.real.income.opex += rd_today               # R&D booked under opex in v1
        sector = model.world.sector(co.primary_sector)
        sector.rd_accumulated += rd_today

    # ---------------------------------------------------------- per-quarter
    def quarter_close(self, model: "Market") -> None:
        """Runs at quarter end BEFORE `company.close_quarter` resets income."""
        co = model.companies[self.company_id]
        if co.lifecycle == Lifecycle.DEAD:
            return
        snap_inc = co.books.real.income
        net_income = snap_inc.revenue - snap_inc.cogs - snap_inc.opex - snap_inc.interest
        self.revenue_history.append(snap_inc.revenue)
        if len(self.revenue_history) > 8:
            self.revenue_history = self.revenue_history[-8:]

        self._pay_dividend(co, net_income)
        self._buyback(co, model)
        self._adjust_debt(co)
        self._update_lifecycle(co)
        self._learn(co, model, net_income)

    def _pay_dividend(self, co: "Company", net_income: float) -> None:
        if co.lifecycle not in (Lifecycle.MATURE, Lifecycle.GROWTH):
            return
        if net_income <= 0:
            return
        payout = net_income * self.strategy["dividend_payout"]
        bal = co.books.real.balance
        if payout > 0 and bal.cash >= payout:
            bal.cash -= payout                              # cash leaves the system

    def _buyback(self, co: "Company", model: "Market") -> None:
        """Spend surplus cash buying shares from the float. Gated by a stock
        price; in v1 the bootstrap seeds stock_price = BVPS so this can run
        even before the M4 order book exists."""
        if co.stock_price <= 0 or co.shares_outstanding <= 0:
            return
        quarterly_opex = co.fixed_opex_per_day * model.cfg.clock.days_per_quarter
        cushion = self.strategy["buyback_cushion_qtrs"] * max(quarterly_opex, 1.0)
        bal = co.books.real.balance
        surplus = bal.cash - cushion
        if surplus <= 0:
            return
        spend = surplus * 0.10                              # buy down 10% of surplus
        shares_bought = spend / co.stock_price
        if shares_bought >= co.shares_outstanding * 0.5:
            return                                          # safety bound
        bal.cash -= spend
        co.shares_outstanding -= shares_bought

    def _adjust_debt(self, co: "Company") -> None:
        """Move debt toward target debt/equity ratio. Borrow → cash in."""
        bal = co.books.real.balance
        equity = bal.equity
        if equity <= 0:
            return
        target_debt = equity * self.strategy["debt_target_ratio"]
        delta = target_debt - bal.debt
        if delta > 0:                                       # borrow
            cash_in = delta * 0.5                           # half-way per quarter
            bal.cash += cash_in
            bal.debt += cash_in
        elif delta < -1.0:                                  # repay
            repay = min(-delta * 0.5, bal.cash * 0.25)
            if repay > 0:
                bal.cash -= repay
                bal.debt -= repay

    def _update_lifecycle(self, co: "Company") -> None:
        """Stage transitions from a short revenue history."""
        rh = self.revenue_history
        if len(rh) < 3:
            return
        recent = rh[-1]
        prev = rh[-3]
        growth = (recent - prev) / max(prev, 1.0)
        if growth > 0.10:
            if co.lifecycle in (Lifecycle.STARTUP, Lifecycle.MATURE, Lifecycle.DECLINE):
                co.lifecycle = Lifecycle.GROWTH
        elif growth < -0.10:
            if co.lifecycle in (Lifecycle.GROWTH, Lifecycle.MATURE):
                co.lifecycle = Lifecycle.DECLINE
        else:
            if co.lifecycle in (Lifecycle.STARTUP, Lifecycle.GROWTH, Lifecycle.DECLINE):
                co.lifecycle = Lifecycle.MATURE

    # ---------------------------------------------------------- learning
    def _learn(self, co: "Company", model: "Market", net_income: float) -> None:
        """Hill-climb on `strategy` from realized utility. Revert if worse."""
        bal = co.books.real.balance
        daily_burn = max(co.fixed_opex_per_day, 1.0)
        runway = bal.cash / daily_burn
        # survival reward: positive when runway > one quarter
        survival_term = (runway - model.cfg.clock.days_per_quarter) \
                        / max(model.cfg.clock.days_per_quarter, 1.0)
        utility = self.w_profit * net_income + self.w_survival * survival_term * 1e5

        if self.last_strategy is not None and self.last_utility is not None:
            if utility < self.last_utility * 0.95:
                # last perturbation hurt — revert
                self.strategy = deepcopy(self.last_strategy)

        # snapshot, then perturb each knob
        self.last_strategy = deepcopy(self.strategy)
        self.last_utility = utility
        step = model.cfg.manager.learning_step
        for k in list(self.strategy.keys()):
            shock = model.np_rng.normal(0.0, step)
            self.strategy[k] = max(0.001, self.strategy[k] * (1 + shock))
        # keep bounded knobs sane
        self.strategy["dividend_payout"] = min(self.strategy["dividend_payout"], 0.9)
        self.strategy["rd_intensity"] = min(self.strategy["rd_intensity"], 0.20)

    # ---------------------------------------------------------- legacy hook
    def learn(self, model: "Market") -> None:
        """Kept for backwards compatibility with the M0 stub call site.

        Real learning now happens inside `quarter_close` so it can read the
        income statement before `company.close_quarter` resets it.
        """
        return
