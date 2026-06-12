"""Sectors, supply-chain graph, niche demand, market clearing (TDD §4.2).

Concepts:

  Sector            a niche with consumer demand + input/output links
  supply_edges      `supply_edges[i] = [j, k]` — sector i consumes from j and k
  input_intensity   `sector.input_intensity[supplier_id] = units of supplier
                    output needed per unit of this sector's output
  avg_unit_price    capacity-weighted average price across companies in sector
  final demand      population * trend_multiplier * final_demand_share  (USD)
  intermediate dem. set each tick by downstream company production         (USD)

Tick contribution of this module (called by `Market.step`):
  1. world.step()           : grow pop, drift trends, recompute final demand,
                              zero intermediate demand, recompute avg prices.
  2. (company.produce runs) : downstream COGS adds to supplier intermediate.
  3. world.clear_markets()  : per-sector demand → revenue via market share.

Niche birth (R&D threshold) and niche death (cannibalize drain) are wired
but dormant in v1 until M3 fills R&D spend and disruption.
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sim.model import Market


# ------------------------------------------------------------------- sectors

@dataclass
class Sector:
    id: int
    name: str
    final_demand_share: float = 0.0      # fraction of consumer wallet
    trend_multiplier: float = 1.0
    alive: bool = True
    cannibalizes: int | None = None
    cannibalize_rate: float = 0.0

    # input/output graph weights — units of supplier output per unit of this
    # sector's output. Empty for raw / pure-service sectors.
    input_intensity: dict[int, float] = field(default_factory=dict)

    # state recomputed each tick
    final_demand: float = 0.0                # USD
    intermediate_demand: float = 0.0         # USD, set by downstream produce()
    avg_unit_price: float = 0.0              # capacity-weighted avg of co prices
    rd_accumulated: float = 0.0              # cumulative R&D (M3)
    # fraction of demanded units that went unfilled at last clearing because
    # firms ran out of inventory. This is the genuine, price-neutral shortage
    # signal that drives new-firm founding (lifecycle.maybe_found_company):
    # it only rises when consumers literally couldn't buy what they wanted, so
    # a falling price level can't manufacture phantom unmet demand.
    unfilled_demand_frac: float = 0.0

    @property
    def total_demand(self) -> float:
        return self.final_demand + self.intermediate_demand


# Starting input-output graph + final-demand shares + intensities.
# Final shares sum to 1.0 (consumer wallet). Intensities are units of
# supplier output required per unit of this sector's output.
_STARTING_SECTORS: list[tuple[str, float, dict[str, float]]] = [
    # (name,            consumer share, {supplier: intensity})
    ("Agriculture",     0.05, {}),
    ("Mining",          0.00, {}),
    ("Energy",          0.15, {"Mining": 0.3}),
    ("Materials",       0.00, {"Mining": 0.2, "Energy": 0.3}),
    ("Consumer Goods",  0.25, {"Agriculture": 0.1, "Materials": 0.2, "Energy": 0.1}),
    ("Tech",            0.20, {"Materials": 0.3, "Energy": 0.1}),
    ("Healthcare",      0.20, {"Materials": 0.2, "Energy": 0.05}),
    ("Finance",         0.15, {}),
]

STARTING_UNIT_PRICE = 10.0      # everyone starts at the same price; M3 differentiates


# ------------------------------------------------------------------- world

@dataclass
class World:
    sectors: list[Sector] = field(default_factory=list)
    population: float = 0.0
    # supply_edges[i] = supplier sector ids that feed sector i
    supply_edges: dict[int, list[int]] = field(default_factory=dict)

    # tuning, copied from config at bootstrap so `step` stays pure
    _pop_growth_per_tick: float = 0.0
    _trend_sigma: float = 0.0
    _trend_reversion: float = 0.01
    _niche_birth_threshold: float = 1e7      # ~10 years at startup R&D rates
    _spend_per_capita: float = 1.0           # $/person/day of consumer demand
    _spend_growth_per_tick: float = 0.0      # daily nominal-demand growth

    # ----------------------------------------------------- bootstrap
    @classmethod
    def bootstrap(cls, model: "Market") -> "World":
        cfg = model.cfg.world
        w = cls(
            population=cfg.population_start,
            _pop_growth_per_tick=(1 + cfg.population_growth_yr)
                                 ** (1 / model.cfg.clock.days_per_year) - 1,
            _trend_sigma=cfg.trend_drift_sigma,
            _spend_per_capita=cfg.consumer_spend_per_capita,
            _spend_growth_per_tick=(1 + cfg.consumer_spend_growth_yr)
                                   ** (1 / model.cfg.clock.days_per_year) - 1,
        )
        name_to_id: dict[str, int] = {}
        for name, share, _intensities in _STARTING_SECTORS:
            sid = model.new_id()
            w.sectors.append(Sector(
                id=sid, name=name,
                final_demand_share=share,
                avg_unit_price=STARTING_UNIT_PRICE,
            ))
            name_to_id[name] = sid
            w.supply_edges[sid] = []
        for (name, _share, intensities), sector in zip(_STARTING_SECTORS, w.sectors):
            supplier_ids = [name_to_id[s] for s in intensities]
            w.supply_edges[sector.id] = supplier_ids
            sector.input_intensity = {name_to_id[s]: coef
                                      for s, coef in intensities.items()}

        w._recompute_final_demand()
        return w

    # ----------------------------------------------------- accessors
    def sector(self, sid: int) -> Sector:
        for s in self.sectors:
            if s.id == sid:
                return s
        raise KeyError(sid)

    def alive_sectors(self) -> list[Sector]:
        return [s for s in self.sectors if s.alive]

    def companies_in(self, model: "Market", sid: int):
        return [c for c in model.companies.values()
                if sid in c.sectors and c.lifecycle.value != "dead"]

    # ----------------------------------------------------- tick: phase 1
    def step(self, model: "Market") -> None:
        self._grow_population()
        self._spend_per_capita *= (1 + self._spend_growth_per_tick)
        self._drift_trends(model)
        self._apply_cannibalize_drain()
        self._recompute_final_demand()
        for s in self.sectors:
            s.intermediate_demand = 0.0
        self._recompute_avg_prices(model)
        self._maybe_birth_niche(model)
        self._maybe_kill_niche(model)

    # ----------------------------------------------------- tick: phase 3
    def clear_markets(self, model: "Market") -> None:
        """Per-sector demand allocation. Runs after every company.produce().

        Market share by fitness = quality / price. Each company's revenue is
        share * total_demand_USD, capped by what it has in inventory. Cash
        flows in; inventory drains. Cogs were already paid during produce.
        """
        for sector in self.sectors:
            if not sector.alive:
                continue
            companies = self.companies_in(model, sector.id)
            if not companies:
                continue
            total_demand_usd = sector.total_demand
            if total_demand_usd <= 0:
                for c in companies:
                    c.market_share[sector.id] = 0.0
                continue
            fitnesses = [c.product_quality / c.price for c in companies]
            total_fit = sum(fitnesses)
            if total_fit <= 0:
                continue
            units_demanded_total = units_unfilled_total = 0.0
            for c, fit in zip(companies, fitnesses):
                share = fit / total_fit
                c.market_share[sector.id] = share
                demand_usd = share * total_demand_usd
                units_demanded = demand_usd / c.price
                units_sold = min(c.inventory_units, units_demanded)
                units_demanded_total += units_demanded
                units_unfilled_total += units_demanded - units_sold
                revenue = units_sold * c.price
                # drain inventory at its average cost AND recognize that cost as
                # COGS — matching the expense to the revenue it produced. This
                # is the accrual half of the capitalize-on-produce change in
                # company.produce: cost sits in inventory until the sale.
                cogs = 0.0
                if c.inventory_units > 0:
                    unit_inv_cost = c.inventory_value / c.inventory_units
                    cogs = units_sold * unit_inv_cost
                    c.inventory_value -= cogs
                c.inventory_units -= units_sold
                c.books.real.balance.inventory = c.inventory_value
                c.books.real.income.revenue += revenue
                c.books.real.income.cogs += cogs
                c.books.real.balance.cash += revenue
            sector.unfilled_demand_frac = (units_unfilled_total / units_demanded_total
                                           if units_demanded_total > 0 else 0.0)

    # ----------------------------------------------------- internals
    def _grow_population(self) -> None:
        self.population *= (1 + self._pop_growth_per_tick)

    def _drift_trends(self, model: "Market") -> None:
        sigma = self._trend_sigma
        theta = self._trend_reversion
        for s in self.sectors:
            if not s.alive:
                continue
            shock = model.np_rng.normal(0.0, sigma)
            log_t = math.log(s.trend_multiplier)
            log_t = log_t * (1 - theta) + shock
            s.trend_multiplier = math.exp(log_t)

    def _apply_cannibalize_drain(self) -> None:
        for s in self.sectors:
            if not s.alive or s.cannibalizes is None or s.cannibalize_rate <= 0:
                continue
            victim = self.sector(s.cannibalizes)
            if victim.alive:
                victim.trend_multiplier *= (1 - s.cannibalize_rate)

    def _recompute_final_demand(self) -> None:
        for s in self.sectors:
            s.final_demand = (self.population * self._spend_per_capita
                              * s.trend_multiplier * s.final_demand_share
                              ) if s.alive else 0.0

    def _recompute_avg_prices(self, model: "Market") -> None:
        """Capacity-weighted average company price per sector.

        Drives downstream COGS this tick: a downstream firm pays
        `intensity * supplier.avg_unit_price` per unit. If supplier managers
        raise prices (M3), downstream COGS rises automatically — that's the
        cost-shock propagation channel.
        """
        for sector in self.sectors:
            companies = self.companies_in(model, sector.id)
            if not companies:
                continue
            total_cap = sum(c.capacity for c in companies)
            if total_cap <= 0:
                continue
            sector.avg_unit_price = sum(c.price * c.capacity for c in companies) / total_cap

    # ---------------------- niche birth / death
    def _maybe_birth_niche(self, model: "Market") -> None:
        """When cumulative R&D crosses threshold, spawn a disruptive niche.

        The new niche cannibalizes a victim sector, slowly draining its
        demand. This creates room for startups in the new niche while old
        leaders in the victim sector decline.
        """
        total_rd = sum(s.rd_accumulated for s in self.sectors if s.alive)
        if total_rd < self._niche_birth_threshold:
            return
        # reset the threshold so this fires again after another burst of R&D
        for s in self.sectors:
            s.rd_accumulated = 0.0
        # pick a victim sector to cannibalize (prefer mature, large sectors)
        victims = [s for s in self.sectors if s.alive and s.final_demand_share > 0]
        if not victims:
            return
        victim = model.np_rng.choice(victims)
        # create new sector
        sid = model.new_id()
        new_niche = Sector(
            id=sid,
            name=f"Niche_{sid}",
            final_demand_share=victim.final_demand_share * 0.3,  # carve out ~30% of victim's share
            avg_unit_price=victim.avg_unit_price,
            cannibalizes=victim.id,
            cannibalize_rate=0.01,  # drain ~1% per tick, ~100 days to flip
        )
        self.sectors.append(new_niche)
        self.supply_edges[sid] = list(self.supply_edges.get(victim.id, []))
        victim.final_demand_share *= 0.7  # victim loses 30% of final demand share

        from sim.events import Event, EventKind
        model.events.emit(Event(
            day=model.clock.calendar.day,
            kind=EventKind.NICHE_BIRTH,
            payload={"sector_id": sid, "name": new_niche.name,
                     "victim_id": victim.id, "victim_name": victim.name},
            narration=(f"Disruptive niche '{new_niche.name}' emerges, "
                       f"cannibalizing {victim.name}"),
        ))

    def _maybe_kill_niche(self, model: "Market") -> None:
        """Mark a sector dead once its trend multiplier collapses from
        cannibalization or other disruption. Dead sectors still hold their
        companies but receive no demand; companies eventually bankrupt."""
        for s in self.sectors:
            if s.alive and s.trend_multiplier < 0.01:
                s.alive = False
                from sim.events import Event, EventKind
                model.events.emit(Event(
                    day=model.clock.calendar.day,
                    kind=EventKind.NICHE_DEATH,
                    payload={"sector_id": s.id, "name": s.name},
                    narration=(f"Sector '{s.name}' collapses — demand "
                               f"drained to zero, firms left stranded"),
                ))
