"""Textual app entry point — the Norton Commander trading desk (M10).

A real-time, two-panel terminal UI over a live `Market`. The sim runs on a
wall-clock timer whose cadence follows `clock.seconds_per_tick`, so the same
paused / 1x / fast / ludicrous speeds the headless loop documents are driven
here by F9. The UI only ever READS the model and routes orders through the
attached `Player` — it never mutates `sim/` state directly, preserving the
sim ↔ ui decoupling.
"""
from __future__ import annotations
from typing import TYPE_CHECKING

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.widgets import DataTable, Static

from config import DEFAULT
from ui import theme
from ui.panels import builders, charts

if TYPE_CHECKING:
    from sim.model import Market


# how often the wall-clock timer fires; sim ticks are metered against
# clock.seconds_per_tick inside the handler so speed control stays in the sim.
_FRAME = 1.0 / 16          # 16 fps display + metering granularity
_MAX_STEPS_PER_FRAME = 64  # keep ludicrous speed from freezing the UI


class MarketApp(App):
    CSS = theme.CSS
    TITLE = "MARKET"

    # All letter keys — macOS function keys need Fn and clash with system
    # controls, so the UI avoids them entirely.
    BINDINGS = [
        ("h", "show('help')", "Help"),
        ("question_mark", "show('help')", "Help"),
        ("t", "show('trade')", "Trade"),
        ("g", "show('chart')", "Chart"),
        ("f", "show('company')", "Company"),
        ("e", "show('ecosystem')", "Ecosystem"),
        ("n", "show('news')", "News"),
        ("space", "cycle_speed", "Speed"),
        ("q", "quit", "Quit"),
        ("b", "trade_buy", "Buy"),
        ("s", "trade_sell", "Sell"),
        ("c", "trade_cover", "Cover"),
        ("x", "trade_cancel", "Cancel"),
        ("plus", "size_up", "Size+"),
        ("equals_sign", "size_up", "Size+"),
        ("minus", "size_down", "Size-"),
        ("1", "size_set(10)", "10"),
        ("2", "size_set(100)", "100"),
        ("3", "size_set(1000)", "1k"),
        ("4", "size_set(10000)", "10k"),
    ]

    def __init__(self, market: "Market") -> None:
        super().__init__()
        self.market = market
        self.mode = "company"
        self.focus_cid: int | None = None
        self.order_size = 100.0
        self.trade_msg = ""
        self._accum = 0.0
        self.cids: list[int] = []

    # ----------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        yield Static(id="statusbar")
        with Horizontal(id="body"):
            with Vertical(id="watchlist-pane"):
                yield Static("WATCHLIST", classes="pane-title")
                yield DataTable(id="watchlist", cursor_type="row",
                                zebra_stripes=False)
            with Vertical(id="detail-pane"):
                yield Static("COMPANY", classes="pane-title", id="detail-title")
                yield Static(id="detail-content")
        yield Static(theme.FOOTER, id="footer")

    def on_mount(self) -> None:
        table = self.query_one("#watchlist", DataTable)
        table.add_columns("TICKER", "SECTOR", "LAST", "CHG%", "MKT CAP")
        self._rebuild_watchlist()
        if self.cids:
            self.focus_cid = self.cids[0]
        table.focus()
        self.refresh_all()
        self.set_interval(_FRAME, self._on_frame)

    # ----------------------------------------------------- the clock
    def _on_frame(self) -> None:
        spt = self.market.clock.seconds_per_tick
        if spt != float("inf"):
            self._accum += _FRAME
            steps = int(self._accum / spt)
            if steps > 0:
                self._accum -= steps * spt
                for _ in range(min(steps, _MAX_STEPS_PER_FRAME)):
                    self.market.step()
        try:
            self.refresh_all()
        except NoMatches:
            # the frame timer can fire one last time while the app is tearing
            # down, after its widgets have been removed — ignore that race.
            pass

    # ----------------------------------------------------- refresh
    def refresh_all(self) -> None:
        self._update_status()
        self._rebuild_watchlist()
        self._update_detail()

    def _update_status(self) -> None:
        m = self.market
        cal = m.clock.calendar
        speed = theme.SPEED_LABEL.get(m.clock.speed, m.clock.speed)
        macro = m.macro
        parts = [
            f"MARKET  day {cal.day:>5}  Q{cal.quarter} Y{cal.year}",
            f"[{speed}]",
            f"rate {macro.rate:.2%}",
            f"infl {macro.inflation:+.1%}",
            f"gap {macro.output_gap:+.1%}",
            f"{macro.phase.value}",
        ]
        if m.player is not None:
            nw = m.player.net_worth(m)
            ret = (nw / m.player.starting_capital - 1.0) if m.player.starting_capital else 0.0
            tag = "RUINED" if m.player.ruined else f"${nw:,.0f} ({ret:+.1%})"
            parts.append(f"you {tag}")
        self.query_one("#statusbar", Static).update("   ".join(parts))

    def _rebuild_watchlist(self) -> None:
        table = self.query_one("#watchlist", DataTable)
        companies = sorted(
            (c for c in self.market.companies.values()
             if c.lifecycle.value != "dead"),
            key=lambda c: c.name)
        self.cids = [c.id for c in companies]
        table.clear()
        for c in companies:
            book = self.market.exchange.books.get(c.id)
            chg = 0.0
            if book and len(book.recent_prices) >= 2 and book.recent_prices[-2] > 0:
                chg = c.stock_price / book.recent_prices[-2] - 1.0
            chg_style = (theme.NORTON_GREEN if chg > 0 else
                         theme.NORTON_RED if chg < 0 else theme.NORTON_GREY)
            sector = builders._sector_name(self.market, c.primary_sector)
            table.add_row(
                Text(c.name, style=theme.NORTON_WHITE),
                Text(sector[:12], style=theme.NORTON_CYAN),
                Text(f"{c.stock_price:,.2f}", style=theme.NORTON_WHITE),
                Text(f"{chg:+.1%}", style=chg_style),
                Text(f"{c.market_cap:,.0f}", style=theme.NORTON_WHITE),
                key=str(c.id),
            )
        # keep the cursor anchored on the focused company across rebuilds
        if self.focus_cid in self.cids:
            idx = self.cids.index(self.focus_cid)
            try:
                table.move_cursor(row=idx)
            except Exception:
                pass
        elif self.cids:
            self.focus_cid = self.cids[min(table.cursor_row, len(self.cids) - 1)]

    def _update_detail(self) -> None:
        title = {
            "company": "COMPANY", "chart": "CHART", "news": "NEWS",
            "ecosystem": "ECOSYSTEM", "trade": "TRADE", "help": "HELP",
        }.get(self.mode, self.mode.upper())
        self.query_one("#detail-title", Static).update(title)

        content = self.query_one("#detail-content", Static)
        if self.mode == "company":
            content.update(builders.build_company(self.market, self.focus_cid))
        elif self.mode == "chart":
            size = content.size
            chart = charts.build_price_chart(
                self.market, self.focus_cid,
                width=max(20, size.width - 2), height=max(8, size.height - 2))
            content.update(Text.from_ansi(chart))
        elif self.mode == "news":
            content.update(builders.build_news(self.market))
        elif self.mode == "ecosystem":
            content.update(builders.build_ecosystem(self.market))
        elif self.mode == "trade":
            content.update(builders.build_trade(
                self.market, self.focus_cid, self.order_size, self.trade_msg))
        elif self.mode == "help":
            content.update(builders.build_help())

    # ----------------------------------------------------- events
    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.row_key is not None and event.row_key.value is not None:
            try:
                self.focus_cid = int(event.row_key.value)
            except (TypeError, ValueError):
                return
            self._update_detail()

    # ----------------------------------------------------- actions
    def action_show(self, mode: str) -> None:
        self.mode = mode
        self._update_detail()

    def action_cycle_speed(self) -> None:
        cyc = theme.SPEED_CYCLE
        cur = self.market.clock.speed
        nxt = cyc[(cyc.index(cur) + 1) % len(cyc)] if cur in cyc else cyc[1]
        self.market.clock.set_speed(nxt)
        self._accum = 0.0
        self._update_status()

    def action_size_set(self, n: int) -> None:
        self.order_size = float(n)
        if self.mode == "trade":
            self._update_detail()

    def action_size_up(self) -> None:
        self.order_size += 100
        if self.mode == "trade":
            self._update_detail()

    def action_size_down(self) -> None:
        self.order_size = max(0.0, self.order_size - 100)
        if self.mode == "trade":
            self._update_detail()

    def _order(self, verb: str) -> None:
        p = self.market.player
        if p is None:
            self.trade_msg = "no player attached"
        elif self.focus_cid is None:
            self.trade_msg = "select a company first"
        elif p.ruined:
            self.trade_msg = "you are ruined — game over"
        elif self.order_size <= 0:
            self.trade_msg = "order size is zero"
        else:
            name = self.market.companies[self.focus_cid].name
            if verb == "buy":
                p.buy(self.focus_cid, self.order_size)
            elif verb == "sell":
                p.sell(self.focus_cid, self.order_size)
            elif verb == "cover":
                p.cover(self.focus_cid, self.order_size)
            self.trade_msg = (f"{verb} {self.order_size:,.0f} {name} "
                              f"queued (market)")
        if self.mode != "trade":
            self.action_show("trade")
        else:
            self._update_detail()

    def action_trade_buy(self) -> None:
        self._order("buy")

    def action_trade_sell(self) -> None:
        self._order("sell")

    def action_trade_cover(self) -> None:
        self._order("cover")

    def action_trade_cancel(self) -> None:
        if self.market.player is not None:
            self.market.player.cancel_pending()
            self.trade_msg = "pending orders cancelled"
        self.action_show("trade")


def run(*, cfg=None) -> None:
    """Build a live market (with a player attached) and launch the TUI."""
    from sim.model import Market

    market = Market(cfg or DEFAULT)
    market.attach_player()
    MarketApp(market).run()
