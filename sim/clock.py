"""Tick loop, calendar, real-time speed control.

1 tick == 1 trading day. The calendar tracks day, quarter, and year so the
model can fire quarterly earnings events without the rest of the sim caring
about wall-clock time.
"""
from dataclasses import dataclass

from config import ClockConfig


@dataclass
class Calendar:
    day: int = 0
    days_per_quarter: int = 63
    days_per_year: int = 252

    @property
    def quarter(self) -> int:
        return self.day // self.days_per_quarter

    @property
    def year(self) -> int:
        return self.day // self.days_per_year

    def is_quarter_end(self) -> bool:
        return self.day > 0 and self.day % self.days_per_quarter == 0

    def is_year_end(self) -> bool:
        return self.day > 0 and self.day % self.days_per_year == 0


class Clock:
    """Wall-clock independent tick counter. UI multiplies by `seconds_per_tick`."""

    def __init__(self, cfg: ClockConfig):
        self.cfg = cfg
        self.calendar = Calendar(
            days_per_quarter=cfg.days_per_quarter,
            days_per_year=cfg.days_per_year,
        )
        self.speed = cfg.default_speed

    def tick(self) -> Calendar:
        self.calendar.day += 1
        return self.calendar

    def set_speed(self, speed: str) -> None:
        if speed not in self.cfg.seconds_per_tick:
            raise ValueError(f"unknown speed {speed!r}")
        self.speed = speed

    @property
    def seconds_per_tick(self) -> float:
        return self.cfg.seconds_per_tick[self.speed]
