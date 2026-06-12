"""VoidOSApp — the persistent Norton-style terminal OS (VOID LEDGER §16).

A single Textual app whose chrome never blanks: a top bar, an optional transit
strip, a dual-pane body (selectable list ⟷ detail), and a footer app-switcher
are always on screen. Switching applications only swaps the body content — every
named app stays reachable by its letter key from anywhere, even mid-travel
(§16.3). A wall-clock timer drives `GameWorld.step()`, metered against the void
clock's `seconds_per_tick`, so paused / normal speed lives in the sim exactly as
the headless loop documents.

The app only READS the game via the pure `ui.void.builders` formatters and
routes the two mutating actions (engage drive, accept job) through the
documented `game/` action functions. It never touches `sim/` state directly.
"""
from __future__ import annotations
from typing import TYPE_CHECKING

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.widgets import DataTable, Static

from ui import theme
from ui.void import shell
from ui.void.builders import APPS, APP_BY_KEY

if TYPE_CHECKING:
    from game.world import GameWorld


_FRAME = 1.0 / 16
_MAX_STEPS_PER_FRAME = 8           # the void clock is slow; cap UI catch-up

_VOID_CSS = f"""
Screen {{
    background: {theme.NORTON_BLUE};
    color: {theme.NORTON_WHITE};
    layers: base overlay;
}}
#topbar {{
    dock: top;
    height: 1;
    background: {theme.NORTON_CYAN};
    color: {theme.NORTON_BLACK};
}}
#transit {{
    dock: top;
    height: 1;
    background: {theme.NORTON_BLUE_HI};
    color: {theme.NORTON_WHITE};
}}
#body {{ height: 1fr; }}
#list-pane {{
    width: 38%;
    border: double {theme.NORTON_CYAN};
    background: {theme.NORTON_BLUE};
}}
#detail-pane {{
    width: 1fr;
    border: double {theme.NORTON_CYAN};
    background: {theme.NORTON_BLUE};
    padding: 0 1;
}}
.pane-title {{
    dock: top;
    height: 1;
    background: {theme.NORTON_CYAN};
    color: {theme.NORTON_BLACK};
    text-style: bold;
    content-align: center middle;
}}
DataTable {{
    background: {theme.NORTON_BLUE};
    color: {theme.NORTON_WHITE};
    height: 1fr;
}}
DataTable > .datatable--header {{
    background: {theme.NORTON_BLUE_HI};
    color: {theme.NORTON_YELLOW};
    text-style: bold;
}}
DataTable > .datatable--cursor {{
    background: {theme.NORTON_YELLOW};
    color: {theme.NORTON_BLUE};
    text-style: bold;
}}
#detail-content {{ height: 1fr; }}
#footer {{
    dock: bottom;
    height: 1;
    background: {theme.NORTON_CYAN};
    color: {theme.NORTON_BLACK};
}}
#boot {{
    layer: overlay;
    width: 100%;
    height: 100%;
    background: {theme.NORTON_BLUE};
    color: {theme.NORTON_GREEN};
    content-align: left middle;
    padding: 1 2;
}}
"""


class VoidOSApp(App):
    CSS = _VOID_CSS
    TITLE = "VOID LEDGER OS"

    BINDINGS = (
        [(app.key, f"switch('{aid}')", app.title) for aid, app in APPS.items()]
        + [
            ("space", "toggle_speed", "Speed"),
            ("t", "engage", "Travel"),
            ("a", "accept", "Accept"),
            ("q", "quit", "Quit"),
        ]
    )

    def __init__(self, gw: "GameWorld") -> None:
        super().__init__()
        self.gw = gw
        self.app_id = "navcomp"
        self.sel: dict[str, str | None] = {}
        self.msg = ""
        self.booted = False
        self._accum = 0.0
        self._cols_app: str | None = None

    # ----------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        yield Static(id="topbar")
        yield Static(id="transit")
        with Horizontal(id="body"):
            with Vertical(id="list-pane"):
                yield Static("", classes="pane-title", id="list-title")
                yield DataTable(id="applist", cursor_type="row",
                                zebra_stripes=False)
            with Vertical(id="detail-pane"):
                yield Static("", classes="pane-title", id="detail-title")
                yield Static(id="detail-content")
        yield Static(id="footer")
        yield Static(shell.boot_text(), id="boot")

    def on_mount(self) -> None:
        self._rebuild_list()
        self.query_one("#applist", DataTable).focus()
        self.refresh_all()
        self.set_interval(_FRAME, self._on_frame)

    # ----------------------------------------------------- boot gate
    def on_key(self, event) -> None:
        if not self.booted:
            self.booted = True
            try:
                self.query_one("#boot").remove()
            except NoMatches:
                pass
            self.gw.market.clock.set_speed("normal")
            self._accum = 0.0
            event.stop()

    # ----------------------------------------------------- the clock
    def _on_frame(self) -> None:
        if self.booted:
            spt = self.gw.market.clock.seconds_per_tick
            if spt != float("inf"):
                self._accum += _FRAME
                steps = int(self._accum / spt)
                if steps > 0:
                    self._accum -= steps * spt
                    for _ in range(min(steps, _MAX_STEPS_PER_FRAME)):
                        if self.gw.pilot is not None and self.gw.pilot.alive:
                            self.gw.step()
        try:
            self.refresh_all()
        except NoMatches:
            pass

    # ----------------------------------------------------- refresh
    def refresh_all(self) -> None:
        self._update_chrome()
        self._rebuild_list()
        self._update_detail()

    def _update_chrome(self) -> None:
        gw, p = self.gw, self.gw.pilot
        self.query_one("#topbar", Static).update(shell.top_bar(gw, p))
        strip = shell.status_strip(gw, p)
        transit = self.query_one("#transit", Static)
        if strip is None:
            transit.display = False
        else:
            transit.display = True
            transit.update(strip)
        legend = APPS[self.app_id].legend
        if self.msg:
            legend = f"{legend}   {self.msg}"
        self.query_one("#footer", Static).update(
            shell.footer_text(self.app_id, legend))

    def _rebuild_list(self) -> None:
        app = APPS[self.app_id]
        table = self.query_one("#applist", DataTable)
        cols, rows = app.list_fn(self.gw)
        if self._cols_app != self.app_id:
            table.clear(columns=True)
            table.add_columns(*cols)
            self._cols_app = self.app_id
        else:
            table.clear()
        for key, cells in rows:
            table.add_row(*cells, key=key)
        self.query_one("#list-title", Static).update(app.list_title)
        # anchor the cursor on the remembered selection
        cur = self.sel.get(self.app_id)
        keys = [k for k, _ in rows]
        if cur in keys:
            try:
                table.move_cursor(row=keys.index(cur))
            except Exception:
                pass
        elif keys:
            self.sel[self.app_id] = keys[0]

    def _update_detail(self) -> None:
        app = APPS[self.app_id]
        self.query_one("#detail-title", Static).update(app.title)
        self.query_one("#detail-content", Static).update(
            app.detail_fn(self.gw, self.sel.get(self.app_id)))

    # ----------------------------------------------------- events
    def on_data_table_row_highlighted(
            self, event: DataTable.RowHighlighted) -> None:
        if event.row_key is not None and event.row_key.value is not None:
            self.sel[self.app_id] = event.row_key.value
            self._update_detail()

    # ----------------------------------------------------- actions
    def action_switch(self, app_id: str) -> None:
        if app_id in APPS:
            self.app_id = app_id
            self.msg = ""
            self._rebuild_list()
            self._update_detail()
            self._update_chrome()

    def action_toggle_speed(self) -> None:
        clk = self.gw.market.clock
        clk.set_speed("paused" if clk.speed != "paused" else "normal")
        self._accum = 0.0
        self._update_chrome()

    def action_engage(self) -> None:
        """NAVCOMP: commit a hop to the selected destination (§6)."""
        if self.app_id != "navcomp":
            return
        p = self.gw.pilot
        sel = self.sel.get("navcomp")
        if p is None or sel is None:
            self.msg = "no destination selected"
        else:
            from game.travel import begin_travel
            ok, msg = begin_travel(self.gw, p, int(sel))
            self.msg = msg
        self.refresh_all()

    def action_accept(self) -> None:
        """JOBS: accept the selected contract (§9)."""
        if self.app_id != "jobs":
            return
        from ui.void.builders import _jobs_index
        p = self.gw.pilot
        sel = self.sel.get("jobs")
        idx = _jobs_index(self.gw)
        if p is None or sel is None or sel not in idx:
            self.msg = "no contract selected"
        else:
            from game.jobs import accept_job
            ok, msg = accept_job(self.gw, p, idx[sel][0])
            self.msg = msg
        self.refresh_all()


def run(*, cfg=None, seed: int | None = None) -> None:
    """Build a fresh world with a pilot and launch the VOID LEDGER OS."""
    from config import VOID_DEFAULT
    from game.world import GameWorld

    cfg = cfg or VOID_DEFAULT
    if seed is not None:
        cfg.seed = seed
    gw = GameWorld.new(cfg)
    gw.attach_pilot("Captain")
    VoidOSApp(gw).run()
