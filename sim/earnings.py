"""Quarterly earnings reports → news feed (M9).

Runs once per quarter, AFTER managers act on the books but BEFORE
`company.close_quarter` resets the income statement, so the just-closed
quarter is still readable. For every live public company it:

  * computes the quarter's net income and EPS,
  * compares EPS against a simple consensus — the trailing average of the
    firm's prior reported EPS — to get a surprise,
  * publishes that surprise on the company (a clean signal hook for the UI
    and for future earnings-reactive archetypes), and
  * emits an EARNINGS event with the numbers plus a human-readable headline.

Price reaction is intentionally NOT hand-wired here: the value archetype
already reads each firm's book equity, so a strong quarter that lifts retained
earnings pulls fair value — and the bids that chase it — up on its own over the
following ticks. Earnings move price the same way everything else does: through
matched orders, never a formula.
"""
from __future__ import annotations
from typing import TYPE_CHECKING

from sim.company import Lifecycle
from sim.events import Event, EventKind

if TYPE_CHECKING:
    from sim.model import Market


def _consensus_eps(history: list[float]) -> float | None:
    """Consensus estimate = mean of the last up-to-4 reported EPS prints.
    None until the firm has reported at least once."""
    if not history:
        return None
    recent = history[-4:]
    return sum(recent) / len(recent)


def _headline(ticker: str, quarter: int, eps: float, expected: float | None,
              surprise: float, revenue: float) -> str:
    base = (f"{ticker} Q{quarter} earnings: EPS ${eps:,.2f} "
            f"on ${revenue:,.0f} revenue")
    if expected is None:
        return base + " (first report)"
    tag = "beat" if surprise > 0.02 else "missed" if surprise < -0.02 else "met"
    return (f"{base} — {tag} the ${expected:,.2f} consensus "
            f"({surprise:+.1%})")


def report_quarter(model: "Market") -> None:
    """Emit one EARNINGS event per live public company for the closing quarter."""
    cal = model.clock.calendar
    for co in model.companies.values():
        if co.lifecycle == Lifecycle.DEAD or not co.is_public:
            continue
        mgr = model.managers.get(co.manager_id)
        if mgr is None:
            continue

        inc = co.books.real.income
        net_income = inc.revenue - inc.cogs - inc.opex - inc.interest
        shares = co.shares_outstanding if co.shares_outstanding > 0 else 1.0
        eps = net_income / shares

        expected = _consensus_eps(mgr.eps_history)
        if expected is not None and abs(expected) > 1e-9:
            surprise = (eps - expected) / abs(expected)
        else:
            surprise = 0.0

        # publish the signal, then record this print into the firm's history
        co.last_earnings_surprise = surprise
        mgr.eps_history.append(eps)
        if len(mgr.eps_history) > 8:
            mgr.eps_history = mgr.eps_history[-8:]

        model.events.emit(Event(
            day=cal.day,
            kind=EventKind.EARNINGS,
            payload={
                "company_id": co.id,
                "ticker": co.name,
                "quarter": cal.quarter,
                "revenue": inc.revenue,
                "net_income": net_income,
                "eps": eps,
                "expected_eps": expected,
                "surprise": surprise,
            },
            narration=_headline(co.name, cal.quarter, eps, expected,
                                surprise, inc.revenue),
        ))
