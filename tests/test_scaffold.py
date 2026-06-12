"""Scaffold smoke tests.

Goals:
  1. Sim core imports without pulling in `ui/`.
  2. The empty world ticks cleanly for many days without exceptions.
  3. Real vs reported books are wired so reported tracks real in v1 but the
     split exists in the type system for v2 fraud.
"""
import sys

from config import Config
from sim.books import BooksPair
from sim.model import Market


def test_sim_does_not_import_ui():
    # The decoupling guarantee: constructing + ticking the sim in a clean
    # interpreter must not pull in any `ui.` module. Checked in a subprocess
    # so an in-session TUI-test import can't produce a false positive.
    from tests._decouple import assert_sim_headless_imports_no_ui
    assert_sim_headless_imports_no_ui(steps=1)


def test_headless_tick_loop_runs():
    market = Market(Config())
    for _ in range(300):                         # > one trading year
        market.step()
    assert market.clock.calendar.day == 300


def test_books_pair_reported_aliases_real_in_v1():
    bp = BooksPair()
    assert bp.reported is bp.real
    assert not bp.is_fraudulent
    # mutating real is automatically visible to agents that read reported
    bp.real.balance.cash = 123.0
    assert bp.reported.balance.cash == 123.0


def test_books_pair_supports_v2_fraud_split():
    # Simulate what v2 will do: rebind reported to a distorted snapshot.
    bp = BooksPair()
    bp.real.balance.cash = 100.0
    bp.reported = bp.real.snapshot()
    bp.reported.balance.cash = 999.0             # the lie
    assert bp.is_fraudulent
    assert bp.real.balance.cash == 100.0
    assert bp.reported.balance.cash == 999.0
