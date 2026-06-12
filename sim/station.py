"""Station entity (VOID LEDGER).

A station is a node in the physical universe graph and a hub for services.
It maps onto a MARKET sim *sector* for its commodity economy (the binding of
live company prices happens in VL-M2); for now it carries the structural
fields the universe generator produces. Nothing here imports `ui/`.
"""
from __future__ import annotations
from dataclasses import dataclass, field

# canonical service set; black_market only appears on black-market nodes
SERVICES = (
    "shipyard", "repair_bay", "refuel", "job_board",
    "bank_branch", "school", "black_market",
)

# which services each station type offers by default (school is ally-gated at
# runtime, present here only as a capability flag)
_TYPE_SERVICES = {
    "industrial":   {"shipyard", "repair_bay", "refuel", "job_board", "bank_branch"},
    "agricultural": {"refuel", "job_board", "bank_branch"},
    "mining":       {"repair_bay", "refuel", "job_board"},
    "trade_hub":    {"shipyard", "repair_bay", "refuel", "job_board",
                     "bank_branch", "school"},
    "military":     {"shipyard", "repair_bay", "refuel", "job_board",
                     "bank_branch", "school"},
    "black_market": {"repair_bay", "refuel", "black_market"},
}

# default security level by type (0-1, high = smuggling caught more often)
_TYPE_SECURITY = {
    "industrial":   0.55,
    "agricultural": 0.40,
    "mining":       0.35,
    "trade_hub":    0.60,
    "military":     0.90,
    "black_market": 0.15,
}


def services_for(stype: str) -> dict[str, bool]:
    on = _TYPE_SERVICES.get(stype, set())
    return {svc: (svc in on) for svc in SERVICES}


def default_security(stype: str) -> float:
    return _TYPE_SECURITY.get(stype, 0.5)


@dataclass
class Station:
    id: int
    name: str
    type: str                      # industrial | agricultural | mining | ...
    faction_id: int
    pos: tuple[float, float]       # 2-D layout coordinate in the unit square
    sector_id: int | None = None   # MARKET sector this node's economy maps to
    security_level: float = 0.5    # 0-1; high = smuggling caught more often
    docking_fee: float = 0.0
    services: dict[str, bool] = field(default_factory=dict)

    def has(self, service: str) -> bool:
        return bool(self.services.get(service, False))
