"""Norton Commander palette + box characters + Textual CSS (M10).

The look is the classic DOS file manager: a saturated blue field, double-line
cyan frames, white body text, and a yellow status/selection accent, with the
function-key legend pinned to the bottom row.
"""

# ------------------------------------------------------------------ palette
NORTON_BLUE = "#0000aa"      # the iconic field
NORTON_BLUE_HI = "#0000dd"   # raised panel background
NORTON_CYAN = "#55ffff"      # frames + headings
NORTON_WHITE = "#ffffff"
NORTON_GREY = "#aaaaaa"
NORTON_YELLOW = "#ffff55"    # selection / accents
NORTON_GREEN = "#55ff55"     # gains
NORTON_RED = "#ff5555"       # losses
NORTON_BLACK = "#000000"

BOX = {
    "tl": "╔", "tr": "╗", "bl": "╚", "br": "╝",
    "h": "═",  "v": "║",
}

# key legend shown in the footer (all letter keys — no function keys, so it
# works on macOS without the Fn modifier)
FOOTER = ("H Help  T Trade  G Chart  F Company  E Ecosystem  N News  "
          "Space Speed  Q Quit")

# speed cycle order used by F9
SPEED_CYCLE = ["paused", "1x", "fast", "ludicrous"]
SPEED_LABEL = {"paused": "PAUSED", "1x": "1x", "fast": "FAST", "ludicrous": "LUDICROUS"}


# ------------------------------------------------------------------ Textual CSS
CSS = f"""
Screen {{
    background: {NORTON_BLUE};
    color: {NORTON_WHITE};
    layers: base overlay;
}}

#statusbar {{
    dock: top;
    height: 3;
    background: {NORTON_CYAN};
    color: {NORTON_BLACK};
    content-align: center middle;
    text-style: bold;
}}

#body {{
    height: 1fr;
}}

#watchlist-pane {{
    width: 46%;
    border: double {NORTON_CYAN};
    background: {NORTON_BLUE};
}}

#detail-pane {{
    width: 1fr;
    border: double {NORTON_CYAN};
    background: {NORTON_BLUE};
    padding: 0 1;
}}

.pane-title {{
    dock: top;
    height: 1;
    background: {NORTON_CYAN};
    color: {NORTON_BLACK};
    text-style: bold;
    content-align: center middle;
}}

DataTable {{
    background: {NORTON_BLUE};
    color: {NORTON_WHITE};
    height: 1fr;
}}

DataTable > .datatable--header {{
    background: {NORTON_BLUE_HI};
    color: {NORTON_YELLOW};
    text-style: bold;
}}

DataTable > .datatable--cursor {{
    background: {NORTON_YELLOW};
    color: {NORTON_BLUE};
    text-style: bold;
}}

#footer {{
    dock: bottom;
    height: 1;
    background: {NORTON_CYAN};
    color: {NORTON_BLACK};
    text-style: bold;
}}

#detail-content {{
    height: 1fr;
}}
"""
