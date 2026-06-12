"""ASCII price chart via plotext (M10).

Renders a company's recent stock-price tape into a coloured ANSI string that
Textual draws inside a Static. The sim is never mutated — we only read the
order book's `recent_prices` history.
"""
from __future__ import annotations
from typing import TYPE_CHECKING

import plotext as plt

if TYPE_CHECKING:
    from sim.model import Market


def build_price_chart(market: "Market", cid: int | None,
                      width: int, height: int) -> str:
    if cid is None or cid not in market.companies:
        return "no instrument selected"
    company = market.companies[cid]
    book = market.exchange.books.get(cid)
    series = list(book.recent_prices) if book else []
    # include the live price so the tape reaches "now" even pre-history
    if company.stock_price > 0:
        series = series + [company.stock_price]
    series = [p for p in series if p and p > 0]
    if len(series) < 2:
        return (f"{company.name}: not enough price history yet "
                f"({len(series)} point(s)) — let the market run.")

    width = max(20, width)
    height = max(8, height)
    xs = list(range(len(series)))
    plt.clf()
    plt.plotsize(width, height)
    plt.theme("dark")
    plt.plot(xs, series, marker="braille", color="cyan")
    last = series[-1]
    first = series[0]
    chg = (last / first - 1.0) * 100 if first else 0.0
    plt.title(f"{company.name}  last {last:,.2f}  ({chg:+.1f}% over "
              f"{len(series)} closes)")
    plt.xlabel("trading days")
    plt.ylabel("price")
    try:
        return plt.build()
    except Exception as exc:                       # plotext is best-effort cosmetics
        return f"chart unavailable: {exc}"
