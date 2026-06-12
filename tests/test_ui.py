"""TUI smoke tests (M10).

These drive the real Textual app through its `run_test` pilot harness, so they
exercise the frame timer, speed control, panel switching, and the player order
path end-to-end — without needing a terminal. The sim itself stays the source
of truth; the UI only reads it and routes orders through `Player`.

`run_test` is async, so each test wraps it in `asyncio.run` (no pytest-asyncio
dependency required).
"""
import asyncio

from config import DEFAULT
from sim.model import Market
from ui.app import MarketApp
from ui.panels import builders, charts


def _fresh_market(days: int = 0) -> Market:
    m = Market(DEFAULT)
    m.attach_player()
    for _ in range(days):
        m.step()
    return m


# --------------------------------------------------------------- builders
def test_builders_render_nonempty():
    m = _fresh_market(80)
    cid = next(iter(m.companies))
    assert str(builders.build_company(m, cid)).strip()
    assert str(builders.build_news(m)).strip()
    assert str(builders.build_ecosystem(m)).strip()
    assert str(builders.build_trade(m, cid, 100.0, "msg")).strip()
    assert str(builders.build_help()).strip()


def test_company_builder_handles_no_selection():
    m = _fresh_market(1)
    assert "Select" in str(builders.build_company(m, None))


def test_chart_builds_with_history():
    m = _fresh_market(40)
    cid = next(iter(m.companies))
    out = charts.build_price_chart(m, cid, 60, 15)
    assert isinstance(out, str) and out


# --------------------------------------------------------------- app/pilot
def test_app_advances_time_on_timer():
    m = _fresh_market()

    async def scenario():
        app = MarketApp(m)
        async with app.run_test() as pilot:
            d0 = m.clock.calendar.day
            await pilot.press("space")       # 1x -> fast
            await pilot.press("space")       # fast -> ludicrous
            await pilot.pause(0.4)
            return d0, m.clock.calendar.day

    d0, d1 = asyncio.run(scenario())
    assert d1 > d0


def test_app_panel_switch_and_pause():
    m = _fresh_market(20)

    async def scenario():
        app = MarketApp(m)
        async with app.run_test() as pilot:
            for key, mode in [("h", "help"), ("g", "chart"),
                              ("e", "ecosystem"), ("n", "news"),
                              ("f", "company"), ("t", "trade")]:
                await pilot.press(key)
                assert app.mode == mode
            # speed cycles paused -> 1x -> fast -> ludicrous -> paused
            speeds = {m.clock.speed}
            for _ in range(4):
                await pilot.press("space")
                speeds.add(m.clock.speed)
            return speeds

    speeds = asyncio.run(scenario())
    assert {"paused", "1x", "fast", "ludicrous"} <= speeds


def test_app_player_order_queues_and_cancels():
    m = _fresh_market(30)

    async def scenario():
        app = MarketApp(m)
        async with app.run_test() as pilot:
            # pause so the order survives to be inspected before a tick drains it
            while m.clock.speed != "paused":
                await pilot.press("space")
            await pilot.press("t")           # trade view
            await pilot.press("3")           # size = 1000
            assert app.order_size == 1000.0
            await pilot.press("b")           # buy -> queue one intent
            queued = len(m.player._pending)
            await pilot.press("x")           # cancel
            cleared = len(m.player._pending)
            return queued, cleared

    queued, cleared = asyncio.run(scenario())
    assert queued == 1
    assert cleared == 0
