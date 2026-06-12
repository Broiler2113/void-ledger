"""Real vs reported books.

In v1 these are identical — `reported` is a live view of `real`. The split
exists now so fraud (v2) can mutate `reported` independently without
restructuring callers. Agents read `reported`; the player reads `real`.
"""
from __future__ import annotations
from dataclasses import dataclass, field, replace


@dataclass
class BalanceSheet:
    cash: float = 0.0
    inventory: float = 0.0
    ppe: float = 0.0          # property, plant, equipment
    debt: float = 0.0

    @property
    def equity(self) -> float:
        return self.cash + self.inventory + self.ppe - self.debt


@dataclass
class IncomeStatement:
    revenue: float = 0.0
    cogs: float = 0.0
    opex: float = 0.0
    interest: float = 0.0

    @property
    def net_income(self) -> float:
        return self.revenue - self.cogs - self.opex - self.interest


@dataclass
class Books:
    balance: BalanceSheet = field(default_factory=BalanceSheet)
    income: IncomeStatement = field(default_factory=IncomeStatement)

    def snapshot(self) -> "Books":
        return Books(
            balance=replace(self.balance),
            income=replace(self.income),
        )


@dataclass
class BooksPair:
    """Real and reported books.

    v1 invariant: `reported is real`. Fraud (v2) breaks this — a manager with
    `fraud_propensity > 0` may publish a distorted snapshot to `reported`,
    leaving `real` honest.
    """
    real: Books = field(default_factory=Books)
    reported: Books = field(default_factory=Books)

    def __post_init__(self) -> None:
        # In v1 reported is the same object as real, so any honest update is
        # automatically visible to agents. v2 fraud will rebind `reported`
        # to a distorted snapshot.
        self.reported = self.real

    @property
    def is_fraudulent(self) -> bool:
        return self.reported is not self.real
