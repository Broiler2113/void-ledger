"""Macro layer: price level, inflation, output gap, cycle, and a reactive
Taylor-rule central bank (TDD §4.4 / M7).

The macro state is *measured* from the live economy each tick — nothing here
is exogenous:

  price_index   consumer-demand-weighted average unit price, indexed to the
                bootstrap level (= 1.0 at day 0).
  inflation     annualized change in that index over the trailing year.
  nominal_gdp   total final (consumer) demand in USD — intermediate demand is
                excluded to avoid double counting.
  real_gdp      nominal_gdp / price_index, smoothed over a quarter (EWMA).
  potential_gdp full-employment output; anchored at the bootstrap level and
                grown with population.
  output_gap    real_gdp / potential_gdp − 1.

The central bank reads inflation + output gap and sets the policy rate by a
Taylor rule with partial adjustment. That rate flows back into the economy as
the base for corporate borrowing (company.produce) and the option discount
rate (instruments.option_fair_value), closing the feedback loop: hot economy →
hikes → pricier debt → managers retrench → cooling, and back again.
"""
from __future__ import annotations
import math
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sim.model import Market


class CyclePhase(str, Enum):
    EXPANSION = "expansion"
    PEAK = "peak"
    CONTRACTION = "contraction"
    TROUGH = "trough"


@dataclass
class MacroState:
    rate: float = 0.03
    inflation: float = 0.02
    phase: CyclePhase = CyclePhase.EXPANSION

    # measured each tick
    price_index: float = 1.0
    nominal_gdp: float = 0.0
    real_gdp: float = 0.0
    potential_gdp: float = 0.0
    output_gap: float = 0.0

    # internals
    _base_price_level: float = 0.0
    _price_hist: deque = field(default_factory=lambda: deque(maxlen=253))
    _gdp_ewma: float = 0.0
    _gap_prev: float = 0.0
    _bootstrapped: bool = False

    # ----------------------------------------------------- measurement
    @staticmethod
    def _consumer_price_level(model: "Market") -> float:
        """Demand-share-weighted average consumer price across live sectors."""
        num = den = 0.0
        for s in model.world.sectors:
            if not s.alive or s.final_demand_share <= 0:
                continue
            num += s.avg_unit_price * s.final_demand_share
            den += s.final_demand_share
        return num / den if den > 0 else 0.0

    @staticmethod
    def _real_output(model: "Market") -> float:
        """Final (consumer) demand as a REAL quantity. `final_demand` is
        population × trend × share — already unpriced — so it is the real
        value-added measure directly. Dividing it by the price index would
        double-count deflation, so we don't."""
        return sum(s.final_demand for s in model.world.sectors if s.alive)

    def bootstrap(self, model: "Market") -> None:
        lvl = self._consumer_price_level(model)
        self._base_price_level = lvl if lvl > 0 else 1.0
        self.price_index = 1.0
        self._price_hist.clear()
        self._price_hist.append(self.price_index)
        real = self._real_output(model)
        self.real_gdp = real
        self.nominal_gdp = real * self.price_index
        self._gdp_ewma = real
        self.potential_gdp = real if real > 0 else 1.0
        self._gap_prev = 0.0
        self._bootstrapped = True

    def observe(self, model: "Market") -> None:
        """Re-measure the economy. Call after world.step (prices + final demand
        are current) and before the central bank reviews the rate."""
        if not self._bootstrapped:
            self.bootstrap(model)
            return
        # price level → index → annualized inflation
        lvl = self._consumer_price_level(model)
        self.price_index = lvl / self._base_price_level if self._base_price_level > 0 else 1.0
        self._price_hist.append(self.price_index)
        self.inflation = self._annualized_inflation(model)

        # real GDP (EWMA-smoothed), potential grows with population
        real = self._real_output(model)
        n = max(1, model.cfg.macro.gdp_ewma_days)
        alpha = 2.0 / (n + 1)
        self._gdp_ewma = (1 - alpha) * self._gdp_ewma + alpha * real
        self.real_gdp = self._gdp_ewma
        self.nominal_gdp = self.real_gdp * self.price_index
        self.potential_gdp *= (1 + model.world._pop_growth_per_tick)
        self.output_gap = (self.real_gdp / self.potential_gdp - 1.0
                           if self.potential_gdp > 0 else 0.0)
        self._update_phase()

    def _annualized_inflation(self, model: "Market") -> float:
        """Annualized change in the price index over the trailing window.

        Annualizing a few days of price history explodes the estimate
        (`ratio ** (252/window)` with window = 2 turns a 1% wobble into +1000%),
        which used to make the central bank panic-hike in the first quarter.
        So we hold inflation at target until we have a minimum window of
        history, then annualize over the ACTUAL window, and clamp the result to
        a sane band — the CB reacts to signal, not to measurement noise.
        """
        hist = self._price_hist
        min_window = model.cfg.macro.inflation_min_window_days
        if len(hist) <= min_window:
            return model.cfg.macro.inflation_target
        window = len(hist) - 1
        ratio = hist[-1] / hist[0] if hist[0] > 0 else 1.0
        if ratio <= 0:
            return 0.0
        year = float(model.cfg.clock.days_per_year)
        infl = ratio ** (year / window) - 1.0
        cap = model.cfg.macro.inflation_measure_cap
        return min(cap, max(-cap, infl))

    def _update_phase(self) -> None:
        gap, prev = self.output_gap, self._gap_prev
        rising = gap > prev
        if gap >= 0:
            self.phase = CyclePhase.EXPANSION if rising else CyclePhase.PEAK
        else:
            self.phase = CyclePhase.TROUGH if rising else CyclePhase.CONTRACTION
        self._gap_prev = gap


class CentralBank:
    """Reactive Taylor-rule agent. Reviews the policy rate on a fixed cadence
    and moves it part-way toward the rule's prescription (partial adjustment),
    clamped between the zero lower bound and a ceiling."""

    def taylor_target(self, model: "Market") -> float:
        m = model.macro
        cfg = model.cfg.macro
        target = (cfg.neutral_real_rate
                  + m.inflation
                  + cfg.taylor_inflation_coef * (m.inflation - cfg.inflation_target)
                  + cfg.taylor_output_coef * m.output_gap)
        return min(cfg.rate_max, max(cfg.rate_min, target))

    def step(self, model: "Market") -> None:
        cal = model.clock.calendar
        if cal.day % model.cfg.macro.cb_cadence_days != 0:
            return
        target = self.taylor_target(model)
        s = model.cfg.macro.rate_smoothing
        old_rate = model.macro.rate
        new_rate = (1 - s) * old_rate + s * target
        new_rate = min(model.cfg.macro.rate_max,
                       max(model.cfg.macro.rate_min, new_rate))
        model.macro.rate = new_rate

        delta = new_rate - old_rate
        if abs(delta) < 1e-6:
            return
        from sim.events import Event, EventKind
        verb = "hikes" if delta > 0 else "cuts"
        model.events.emit(Event(
            day=cal.day,
            kind=EventKind.RATE_DECISION,
            payload={"old_rate": old_rate, "new_rate": new_rate,
                     "delta": delta, "inflation": model.macro.inflation,
                     "output_gap": model.macro.output_gap},
            narration=(f"Central bank {verb} policy rate to {new_rate:.2%} "
                       f"({delta:+.2%}) — inflation {model.macro.inflation:.1%}, "
                       f"output gap {model.macro.output_gap:+.1%}"),
        ))
