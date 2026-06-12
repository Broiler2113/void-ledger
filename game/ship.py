"""Ship entity (VOID LEDGER §10).

The ship is a balance sheet: a hull, a fuel tank, a cargo hold of lots, and a
set of installed components that modify travel and risk. It is pure state +
local mechanics — no MARKET sim, no UI, no travel orchestration (that lives in
game/travel.py). Component prices later link to a MARKET "ship hardware" niche.
"""
from __future__ import annotations
from dataclasses import dataclass, field

COMPONENT_KINDS = ("engine", "scanner", "shield_gen",
                   "cargo_expander", "smuggling_bay")


@dataclass
class Component:
    kind: str
    tier: int = 1                  # 1 = baseline; higher = better
    value: float = 0.0             # purchase value (credits)


@dataclass
class CargoLot:
    good: str                      # MARKET sector name or commodity label
    units: float
    unit_cost: float               # acquisition cost per unit (credits)
    contraband: bool = False
    contract_id: int | None = None # set when the lot is a job's cargo

    @property
    def value(self) -> float:
        return self.units * self.unit_cost


@dataclass
class Ship:
    id: int
    name: str
    ship_class: str
    purchase_value: float
    hull_integrity: float = 100.0          # 0-100; 0 = destroyed
    fuel_current: float = 0.0
    fuel_capacity: float = 100.0
    cargo_hold_capacity: float = 50.0      # base; expander adds on top
    cargo: list[CargoLot] = field(default_factory=list)
    components: dict[str, Component] = field(default_factory=dict)
    # black-market hacking tools (name -> tier); destroyed with the ship (§14.3)
    tools: dict[str, int] = field(default_factory=dict)
    maintenance_due: int = 120             # ticks until next service
    loan_lien: float = 0.0                 # outstanding ship loan
    insured: bool = False
    destroyed: bool = False

    # ----------------------------------------------------- component tiers
    def tier(self, kind: str) -> int:
        comp = self.components.get(kind)
        return comp.tier if comp else 0

    # ----------------------------------------------------- capacity
    def cargo_capacity(self, cfg) -> float:
        bonus = cfg.cargo_expander_bonus[
            min(self.tier("cargo_expander"), len(cfg.cargo_expander_bonus) - 1)]
        return self.cargo_hold_capacity + bonus

    def cargo_used(self) -> float:
        return sum(lot.units for lot in self.cargo)

    def cargo_free(self, cfg) -> float:
        return max(0.0, self.cargo_capacity(cfg) - self.cargo_used())

    def cargo_value(self) -> float:
        return sum(lot.value for lot in self.cargo)

    def contraband_value(self) -> float:
        return sum(lot.value for lot in self.cargo if lot.contraband)

    def has_contraband(self) -> bool:
        return any(lot.contraband for lot in self.cargo)

    # ----------------------------------------------------- fuel
    def fuel_frac(self) -> float:
        return self.fuel_current / self.fuel_capacity if self.fuel_capacity else 0.0

    def burn_fuel(self, units: float) -> None:
        self.fuel_current = max(0.0, self.fuel_current - units)

    def refuel(self, units: float) -> float:
        """Add up to `units` of fuel; return units actually added."""
        room = self.fuel_capacity - self.fuel_current
        added = max(0.0, min(units, room))
        self.fuel_current += added
        return added

    def effective_fuel_cost(self, cfg, base_fuel_cost: float) -> float:
        """Fuel a route consumes after engine efficiency."""
        eff = cfg.engine_efficiency[
            min(self.tier("engine"), len(cfg.engine_efficiency) - 1)]
        return base_fuel_cost / eff

    def speed_multiplier(self, cfg) -> float:
        return cfg.engine_speed[
            min(self.tier("engine"), len(cfg.engine_speed) - 1)]

    # ----------------------------------------------------- hull
    def hull_frac(self) -> float:
        return self.hull_integrity / 100.0

    def damage_after_shield(self, cfg, raw: float) -> float:
        absorb = cfg.shield_absorb[
            min(self.tier("shield_gen"), len(cfg.shield_absorb) - 1)]
        return raw * (1.0 - absorb)

    def take_hull_damage(self, cfg, raw: float) -> float:
        """Apply shield-reduced damage. Returns the damage actually dealt.
        Sets `destroyed` if integrity hits 0."""
        dealt = self.damage_after_shield(cfg, raw)
        self.hull_integrity = max(0.0, self.hull_integrity - dealt)
        if self.hull_integrity <= 0.0:
            self.destroyed = True
        return dealt

    def repair_cost(self, cfg) -> float:
        return (100.0 - self.hull_integrity) * cfg.hull_repair_rate

    def repair(self, cfg, credits: float) -> float:
        """Spend up to `credits` on hull repair; return credits spent."""
        missing = 100.0 - self.hull_integrity
        if missing <= 0:
            return 0.0
        affordable_points = credits / cfg.hull_repair_rate
        points = min(missing, affordable_points)
        self.hull_integrity += points
        return points * cfg.hull_repair_rate

    def smuggling_detect_mult(self, cfg) -> float:
        return cfg.smuggling_detect_mult[
            min(self.tier("smuggling_bay"), len(cfg.smuggling_detect_mult) - 1)]


def starter_ship(cfg, ship_id: int = 0, name: str = "Rustbucket") -> Ship:
    """A bare, fully-fuelled starter hull with a tier-1 engine only."""
    s = Ship(
        id=ship_id,
        name=name,
        ship_class="Mule-class freighter",
        purchase_value=cfg.start_ship_value,
        hull_integrity=cfg.start_hull,
        fuel_capacity=cfg.start_fuel_capacity,
        fuel_current=cfg.start_fuel_capacity,
        cargo_hold_capacity=cfg.start_cargo_capacity,
        maintenance_due=cfg.maintenance_interval,
        components={"engine": Component("engine", tier=1, value=0.0)},
    )
    return s
