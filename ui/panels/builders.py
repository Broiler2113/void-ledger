"""Right-pane content builders (M10).

Each function takes the live `Market` (read-only) and returns a Rich
renderable that a Textual `Static` can display. Nothing here mutates `sim/`;
the only write path to the world is the player's order API, invoked from the
app, never from a builder.
"""
from __future__ import annotations
from typing import TYPE_CHECKING

from rich.table import Table
from rich.text import Text

from ui import theme

if TYPE_CHECKING:
    from sim.model import Market


# event-kind → colour for the news feed
_KIND_COLOUR = {
    "rate_decision": theme.NORTON_YELLOW,
    "earnings": theme.NORTON_CYAN,
    "margin_call": theme.NORTON_RED,
    "bankruptcy": theme.NORTON_RED,
    "ipo": theme.NORTON_GREEN,
    "niche_birth": theme.NORTON_GREEN,
    "niche_death": theme.NORTON_RED,
}


def _sector_name(market: "Market", sid: int) -> str:
    try:
        return market.world.sector(sid).name
    except KeyError:
        return "?"


def _fmt(x: float) -> str:
    return f"{x:,.0f}"


# ---------------------------------------------------------------- company
def build_company(market: "Market", cid: int | None) -> Text:
    if cid is None or cid not in market.companies:
        return Text("Select a company in the watchlist (↑/↓).",
                    style=theme.NORTON_GREY)
    c = market.companies[cid]
    bal = c.books.real.balance
    equity = bal.equity
    pb = (c.market_cap / equity) if equity > 0 else float("nan")

    t = Text()
    t.append(f"{c.name}", style=f"bold {theme.NORTON_YELLOW}")
    t.append(f"   {_sector_name(market, c.primary_sector)}",
             style=theme.NORTON_CYAN)
    t.append(f"   [{c.lifecycle.value}{'' if c.is_public else ' · private'}]\n\n",
             style=theme.NORTON_GREY)

    def row(label: str, value: str, style: str = theme.NORTON_WHITE) -> None:
        t.append(f"  {label:<22}", style=theme.NORTON_GREY)
        t.append(f"{value}\n", style=style)

    row("stock price", f"${c.stock_price:,.2f}")
    row("market cap", f"${_fmt(c.market_cap)}")
    row("shares out", _fmt(c.shares_outstanding))
    row("price / book", f"{pb:,.2f}x" if equity > 0 else "n/a")
    t.append("\n")
    row("product price", f"${c.price:,.2f}")
    row("capacity / day", _fmt(c.capacity))
    row("product quality", f"{c.product_quality:,.2f}")
    t.append("\n")
    row("cash", f"${_fmt(bal.cash)}")
    row("inventory", f"${_fmt(bal.inventory)}")
    row("PP&E", f"${_fmt(bal.ppe)}")
    row("debt", f"${_fmt(bal.debt)}")
    row("equity (book)", f"${_fmt(equity)}")
    t.append("\n")
    surf = c.last_earnings_surprise
    surf_style = (theme.NORTON_GREEN if surf > 0 else
                  theme.NORTON_RED if surf < 0 else theme.NORTON_GREY)
    row("last EPS surprise", f"{surf:+.1%}", surf_style)

    # player position, if any
    p = market.player
    if p is not None:
        held = p.holdings.get(cid, 0.0)
        if abs(held) > 1e-9:
            t.append("\n")
            side = "LONG" if held > 0 else "SHORT"
            pos_style = theme.NORTON_GREEN if held > 0 else theme.NORTON_RED
            row("your position",
                f"{side} {abs(held):,.0f} @ mkt = ${held * c.stock_price:,.0f}",
                pos_style)
    return t


# ---------------------------------------------------------------- news
def build_news(market: "Market", n: int = 24) -> Text:
    events = market.events.recent(n)
    if not events:
        return Text("No news yet — the market just opened.",
                    style=theme.NORTON_GREY)
    t = Text()
    for e in reversed(events):                     # newest first
        if not e.narration:
            continue
        colour = _KIND_COLOUR.get(e.kind.value, theme.NORTON_WHITE)
        t.append(f"  day {e.day:>5}  ", style=theme.NORTON_GREY)
        t.append(f"{e.narration}\n", style=colour)
    return t


# ---------------------------------------------------------------- ecosystem
def build_ecosystem(market: "Market") -> Text:
    """Sector map: each live sector sized by aggregate company market cap,
    drawn as a proportional bar — a text 'treemap' of where value sits."""
    rows = []
    for s in market.world.sectors:
        comps = [c for c in market.companies.values()
                 if c.primary_sector == s.id and c.lifecycle.value != "dead"]
        mcap = sum(c.market_cap for c in comps)
        rows.append((s, len(comps), mcap))
    total_mcap = sum(r[2] for r in rows) or 1.0
    rows.sort(key=lambda r: r[2], reverse=True)

    t = Text()
    t.append("  sector              firms     market cap   share\n",
             style=f"bold {theme.NORTON_YELLOW}")
    for s, ncomp, mcap in rows:
        share = mcap / total_mcap
        bar = "█" * int(round(share * 28))
        name = s.name if s.alive else f"{s.name} (dead)"
        colour = theme.NORTON_CYAN if s.alive else theme.NORTON_RED
        t.append(f"  {name:<18}", style=colour)
        t.append(f"{ncomp:>4}   ", style=theme.NORTON_WHITE)
        t.append(f"${mcap:>13,.0f}  ", style=theme.NORTON_WHITE)
        t.append(f"{share:>5.1%}\n", style=theme.NORTON_GREY)
        t.append(f"  {bar}\n", style=theme.NORTON_GREEN)
    return t


# ---------------------------------------------------------------- trade
def build_trade(market: "Market", cid: int | None, order_size: float,
                last_msg: str) -> Text:
    p = market.player
    t = Text()
    if p is None:
        return Text("No player attached.", style=theme.NORTON_RED)

    nw = p.net_worth(market)
    ret = (nw / p.starting_capital - 1.0) if p.starting_capital else 0.0
    status = "RUINED" if p.ruined else "solvent"
    st_style = theme.NORTON_RED if p.ruined else theme.NORTON_GREEN
    t.append("  YOUR ACCOUNT  ", style=f"bold {theme.NORTON_YELLOW}")
    t.append(f"[{status}]\n\n", style=st_style)
    t.append(f"  cash        ${p.cash:>16,.0f}\n", style=theme.NORTON_WHITE)
    t.append(f"  net worth   ${nw:>16,.0f}  ", style=theme.NORTON_WHITE)
    t.append(f"({ret:+.2%})\n\n",
             style=theme.NORTON_GREEN if ret >= 0 else theme.NORTON_RED)

    if cid is not None and cid in market.companies:
        c = market.companies[cid]
        held = p.holdings.get(cid, 0.0)
        t.append(f"  target: ", style=theme.NORTON_GREY)
        t.append(f"{c.name}", style=f"bold {theme.NORTON_CYAN}")
        t.append(f"  @ ${c.stock_price:,.2f}\n", style=theme.NORTON_WHITE)
        pos = ("flat" if abs(held) < 1e-9 else
               f"{'LONG' if held > 0 else 'SHORT'} {abs(held):,.0f}")
        t.append(f"  position: {pos}\n", style=theme.NORTON_WHITE)
    else:
        t.append("  select a company in the watchlist first\n",
                 style=theme.NORTON_GREY)

    t.append(f"\n  order size: ", style=theme.NORTON_GREY)
    t.append(f"{order_size:,.0f} shares\n", style=f"bold {theme.NORTON_YELLOW}")
    t.append("\n  keys:\n", style=theme.NORTON_GREY)
    t.append("    b  buy (market)        s  sell / short\n", style=theme.NORTON_WHITE)
    t.append("    c  cover short         x  cancel pending\n", style=theme.NORTON_WHITE)
    t.append("    +/- size ±100      1/2/3/4 size 10/100/1k/10k\n",
             style=theme.NORTON_WHITE)

    pend = len(p._pending)
    if pend:
        t.append(f"\n  {pend} order(s) queued for next tick\n",
                 style=theme.NORTON_YELLOW)
    if last_msg:
        t.append(f"\n  » {last_msg}\n", style=theme.NORTON_CYAN)
    return t


# ---------------------------------------------------------------- help
def build_help() -> Text:
    t = Text()
    t.append("MARKET — keyboard reference\n\n", style=f"bold {theme.NORTON_YELLOW}")
    lines = [
        ("h  or  ?", "this help"),
        ("t", "trade ticket (buy/sell the selected company)"),
        ("g", "price chart (graph) of the selected company"),
        ("f", "company fundamentals"),
        ("e", "ecosystem map (sectors by market cap)"),
        ("n", "news feed"),
        ("space", "cycle speed: paused → 1x → fast → ludicrous"),
        ("q", "quit"),
        ("↑ / ↓", "move the watchlist cursor"),
        ("b / s / c", "(in any view) buy / sell / cover selected name"),
        ("x", "cancel pending orders"),
        ("1 / 2 / 3 / 4", "order size 10 / 100 / 1k / 10k    +/- adjust ±100"),
    ]
    for k, v in lines:
        t.append(f"  {k:<14}", style=theme.NORTON_CYAN)
        t.append(f"{v}\n", style=theme.NORTON_WHITE)
    t.append("\n  The price you see is the last matched trade — never a "
             "formula.\n", style=theme.NORTON_GREY)
    t.append("  Over-leverage and the margin cascade can wipe you out.\n",
             style=theme.NORTON_GREY)
    return t
