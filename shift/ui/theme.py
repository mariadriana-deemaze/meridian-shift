"""DESIGN.md, read rather than retyped.

`DESIGN.md` carries its tokens as YAML front matter, which is the whole reason
it has front matter: one source for the deck and for this UI. Copying the hex
values into Python would drift, and the drift would be invisible — a card the
wrong green looks deliberate.

So this module parses the file at import. `pyyaml` is already a dependency and
the file ships with the repo, so there is nothing to install and nothing to
generate.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml

DESIGN_PATH = Path(__file__).resolve().parents[2] / "DESIGN.md"

# The nine the feed can emit. `DESIGN.md` §Components lists the same nine;
# the two have to agree or a tag renders unstyled.
Tag = Literal[
    "TOOL", "CONTRACT", "MEMORY", "ACTION", "CONFIRMED", "REJECTED", "FAILED", "OPEN", "GAP"
]

# One card per seat, plus `código` — which DESIGN.md is explicit is *not* an
# agent. It is where a control refusal lands, and there are five controls to
# attribute. `baseline` is the single agent of `shift/operator/baseline.py`:
# never on the board at the same time as the three seats, but it owns rows the
# feed must attribute to something, so it is a seat here.
SEATS: tuple[str, ...] = ("lead", "triage", "resolver", "code", "baseline")
SEAT_LABEL: dict[str, str] = {
    "lead": "Lead",
    "triage": "Triage",
    "resolver": "Resolver",
    "code": "código",
    "baseline": "Agente único",
}
# Portuguese, matching the Proposta, and saying what each seat actually does.
SEAT_ROLE: dict[str, str] = {
    "lead": "orquestra, memória e relatório — não chega a nenhum servidor",
    "triage": "lê e afirma, só com evidência — não age",
    "resolver": "age sobre uma causa afirmada — não tem memória",
    "code": "contratos e controlos — não é um agente",
    "baseline": "lê, decide e age — mais alcance, os mesmos controlos",
}


# Flat line icons, inline rather than an emoji or an icon font. An emoji is
# whatever the viewer's OS decides it is — colour, weight and baseline all vary
# — and Streamlit's Material Symbols belongs to Streamlit, so borrowing the
# family name would break the day it changes. These inherit `currentColor`, so
# they take the card's state colour for free.
ICON_MODEL = (
    '<svg viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" '
    'stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round">'
    # No side pins: at 11px anything touching the viewBox edge clips.
    '<rect x="2.4" y="5.6" width="11.2" height="8.2" rx="2.4"/>'
    '<path d="M8 2.4v3.2"/>'
    '<circle cx="5.9" cy="9.7" r="1" fill="currentColor" stroke="none"/>'
    '<circle cx="10.1" cy="9.7" r="1" fill="currentColor" stroke="none"/>'
    "</svg>"
)
ICON_INFO = (
    '<svg viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" '
    'stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round">'
    '<circle cx="8" cy="8" r="6.2"/><path d="M8 7.3v4"/>'
    '<circle cx="8" cy="4.9" r="0.75" fill="currentColor" stroke="none"/>'
    "</svg>"
)
# A shield, not a second robot: this card is the controls, not a seat.
ICON_CODE = (
    '<svg viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" '
    'stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M8 1.8l5.2 2.1v4.3c0 3.1-2.3 5.4-5.2 6-2.9-.6-5.2-2.9-5.2-6V3.9L8 1.8z"/>'
    '<path d="M5.9 8.1l1.5 1.5 2.7-2.9"/>'
    "</svg>"
)


@lru_cache(maxsize=1)
def tokens() -> dict[str, Any]:
    """The front matter of DESIGN.md, parsed once."""
    text = DESIGN_PATH.read_text(encoding="utf-8")
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if match is None:
        raise RuntimeError(f"{DESIGN_PATH} has no YAML front matter to read tokens from")
    parsed: dict[str, Any] = yaml.safe_load(match.group(1))
    return parsed


def color(name: str) -> str:
    """One colour token, by its DESIGN.md name (e.g. `surface-container`)."""
    palette: dict[str, str] = tokens()["colors"]
    if name not in palette:
        raise KeyError(f"{name!r} is not a DESIGN.md colour; inventing one is a don't")
    return palette[name]


# Each tag's fill and ink, named by colour role so DESIGN.md stays in charge.
# Mapping follows its Components and Colors sections: amber only for action,
# kelp for done, lamp yellow for attention, coral for refusal, neutral for the
# quiet rows.
TAG_ROLE: dict[Tag, tuple[str, str]] = {
    "TOOL": ("surface-container", "on-surface-variant"),
    "MEMORY": ("surface-container", "on-surface-variant"),
    "CONTRACT": ("surface-variant", "on-surface"),
    "ACTION": ("primary-container", "on-primary-container"),
    "CONFIRMED": ("tertiary", "on-tertiary"),
    "REJECTED": ("error-container", "on-error-container"),
    "FAILED": ("error-container", "on-error-container"),
    "OPEN": ("secondary-container", "on-secondary-container"),
    "GAP": ("secondary-container", "on-secondary-container"),
}

CardState = Literal["idle", "working", "waiting", "done", "error"]

# State is carried by an accent edge and the status dot, **not** by flooding
# the card with a container fill. DESIGN.md maps each state to a colour role
# and that mapping is kept exactly; only how much surface it covers changed.
# Four saturated fills swapping on every replay tick read as an alarm panel,
# which is the opposite of the "calm, dense, operational" the same file asks
# for. The accent says the same thing quietly.
STATE_ACCENT: dict[CardState, str] = {
    "idle": "outline",
    "working": "primary",
    "waiting": "secondary",
    "done": "tertiary",
    "error": "error",
}
STATE_WORD: dict[CardState, str] = {
    "idle": "em espera",
    "working": "a trabalhar",
    "waiting": "atenção",
    "done": "concluído",
    "error": "recusado",
}


def css() -> str:
    """The one <style> block. Hierarchy is fill plus a 1px outline, never shadow."""
    tag_rules = "\n".join(
        f'.sh-tag[data-tag="{tag}"]{{background:{color(fill)};color:{color(ink)};}}'
        for tag, (fill, ink) in TAG_ROLE.items()
    )
    card_rules = "\n".join(
        f'.sh-card[data-state="{state}"]{{border-left-color:{color(accent)};}}\n'
        f'.sh-card[data-state="{state}"] .sh-dot{{background:{color(accent)};}}\n'
        f'.sh-card[data-state="{state}"] .sh-state{{color:{color(accent)};}}'
        for state, accent in STATE_ACCENT.items()
    )
    return f"""<style>
@import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;600;700&family=IBM+Plex+Sans:wght@400;600&display=swap');

:root {{
  --sh-surface: {color("surface")};
  --sh-container: {color("surface-container")};
  --sh-variant: {color("surface-variant")};
  --sh-on: {color("on-surface")};
  --sh-muted: {color("on-surface-variant")};
  --sh-outline: {color("outline")};
  --sh-primary: {color("primary")};
  --sh-secondary: {color("secondary")};
  --sh-tertiary: {color("tertiary")};
  --sh-error: {color("error")};
  --sh-mono: "JetBrains Mono", ui-monospace, Menlo, Consolas, monospace;
  --sh-sans: "IBM Plex Sans", ui-sans-serif, system-ui, sans-serif;
}}

.stApp, [data-testid="stAppViewContainer"] {{ background: var(--sh-surface); }}
html, body, [class*="st-"] {{ font-family: var(--sh-sans); color: var(--sh-on); }}

[data-testid*="Icon"] {{
  font-family: "Material Symbols Rounded", "Material Icons" !important;
}}

/* Operational voice: ids, clocks, tags, titles. */
.sh-mono, .sh-tag, .sh-time, .sh-card-name, .sh-title {{ font-family: var(--sh-mono); }}
.sh-title {{ font-size: 28px; font-weight: 700; letter-spacing: -0.02em; margin: 0; }}
.sh-kicker {{
  font-family: var(--sh-mono); font-size: 13px; font-weight: 700;
  letter-spacing: 0.08em; text-transform: uppercase; color: var(--sh-primary);
}}

/* Vertical rhythm. DESIGN.md asks for density, which is not the same as
   crowding — sections need to be separable at a glance. One scale, 8/16/28,
   rather than a sprinkling of empty st.write() calls. */
.sh-section {{ margin-top: 28px; }}
.sh-section .sh-kicker {{ margin-bottom: 10px; }}
.sh-chips {{ margin-top: 10px; }}
.sh-transport {{ line-height: 40px; }}

/* The transport row sat flush against the feed, reading as part of it.
   Streamlit puts the buttons in their own horizontal block, so the gap has to
   go there rather than on the feed itself. */
[data-testid="stHorizontalBlock"]:has(.sh-transport) {{ margin-top: 16px; }}

/* Long case titles were hard-cut mid-word by the select's overflow. Ellipsis
   so it reads as "there is more", not as a rendering fault. */
[data-baseweb="select"] div {{
  text-overflow: ellipsis; white-space: nowrap; overflow: hidden;
}}

/* The board is a flow, not a row of four equal boxes: the Lead holds the
   left, both specialists branch off it, and what they produce passes through
   `código` before it reaches the world. One CSS grid rather than st.columns,
   because columns cannot span rows or put an arrow between two cells. */
.sh-board {{
  display: grid; gap: 0 2px; align-items: stretch;
  margin: 10px 0 22px;
  grid-template-columns: 1.15fr 30px 1fr 30px 0.95fr 26px 74px;
  grid-template-areas:
    "dl ar1 rec ar3 code ar5 sim"
    "dl ar2 rem ar4 code ar5 sim";
}}

/* The baseline is the same flow with the middle column taken out: one agent,
   still through `código`, still into the world. Drawing the two specialist
   cards greyed out would suggest seats that exist and are idle; there are
   none. */
.sh-board[data-shape="baseline"] {{
  grid-template-columns: 1.6fr 30px 0.95fr 26px 74px;
  grid-template-areas:
    "one ar3 code ar5 sim"
    "one ar4 code ar5 sim";
}}
.sh-slot {{ display: flex; align-items: center; justify-content: center; }}

/* Arrows light only while the flow is passing through them, which is what
   makes the replay legible without reading the feed. */
.sh-arrow {{
  font-family: var(--sh-mono); font-size: 15px; color: var(--sh-outline);
  transition: color 160ms ease;
}}
.sh-arrow[data-live="1"] {{ color: var(--sh-primary); }}
/* `box-sizing` like the cards have it: the column is 74px, and padding plus a
   border on top of that pushed the box past the right edge of the page, where
   Streamlit clipped it. */
.sh-sim {{
  font-family: var(--sh-mono); font-size: 10px; font-weight: 600;
  letter-spacing: 0.04em; color: var(--sh-muted); text-align: center;
  border: 1px dashed var(--sh-outline); border-radius: 8px;
  padding: 10px 4px; margin: 4px 0; box-sizing: border-box;
  display: flex; align-items: center; justify-content: center;
}}

/* Cards. 10px, 1px outline, no shadow; state lives in the left edge only. */
.sh-card {{
  background: var(--sh-container);
  border: 1px solid var(--sh-outline); border-left: 3px solid var(--sh-outline);
  border-radius: 10px; padding: 11px 13px; box-sizing: border-box;
  margin: 4px 0; overflow: hidden; display: flex; flex-direction: column;
  transition: border-left-color 160ms ease, opacity 160ms ease;
}}
/* Everything top-aligned. The Lead and `código` span both specialist rows,
   and centring their content only moved the empty space around — the extra
   height is filled with more of their log instead. */
.sh-card[data-state="idle"] {{ opacity: 0.45; }}
/* The one glow DESIGN.md allows, at a weight that does not flash. */
.sh-card[data-state="working"] {{ box-shadow: 0 0 0 2px {color("primary")}26; }}
.sh-card-head {{
  display: flex; align-items: baseline; justify-content: space-between; gap: 8px;
}}
.sh-card-name {{ font-size: 14px; font-weight: 700; }}
.sh-state {{
  font-family: var(--sh-mono); font-size: 10px; font-weight: 600;
  letter-spacing: 0.04em; text-transform: uppercase; white-space: nowrap;
}}
/* The seat's job is reference, not something to read every tick — it moved
   behind the info icon so the card's body is the log. */
.sh-info {{
  display: inline-flex; width: 12px; height: 12px; margin-left: 5px;
  color: var(--sh-muted); cursor: help; vertical-align: -1px;
}}
.sh-info svg {{ width: 12px; height: 12px; }}
.sh-card-model {{
  font-family: var(--sh-mono); font-size: 10px; letter-spacing: 0.03em;
  color: var(--sh-muted); margin-top: 7px; align-self: flex-start;
  border: 1px solid var(--sh-outline); border-radius: 4px; padding: 3px 7px;
  display: inline-flex; align-items: center; gap: 5px; line-height: 1;
}}
.sh-card-model svg {{ width: 11px; height: 11px; flex: none; opacity: 0.9; }}
/* Each line the seat produced carries its own tag chip, the same vocabulary
   as the feed — plain `CONTRACT · …` text had no contrast against the body. */
.sh-card-log {{ margin-top: 9px; display: flex; flex-direction: column; gap: 7px; }}
.sh-act {{ display: flex; gap: 7px; align-items: flex-start; }}
.sh-act .sh-tag {{ flex: none; }}
.sh-act-text {{
  font-size: 12.5px; line-height: 1.35;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden;
}}
.sh-dot {{
  display: inline-block; width: 8px; height: 8px; border-radius: 9999px;
  margin-right: 6px; background: var(--sh-outline);
}}
{card_rules}

/* Feed. Night Harbor well, scrolling inside itself. */
/* The grid lives on the **feed**, not on each row, with the rows as
   `display: contents`. A grid per row makes `max-content` a per-row
   measurement, so every row sized its tag column to its own tag and the text
   beside it started at a different x on every line. One grid means one set of
   columns for the whole table. */
.sh-feed {{
  background: var(--sh-surface); border: 1px solid var(--sh-outline);
  border-radius: 10px; padding: 14px 16px; max-height: 352px; overflow-y: auto;
  display: grid; grid-template-columns: 48px 176px max-content 1fr;
  gap: 0 14px; align-items: baseline; align-content: start;
}}
.sh-row {{ display: contents; }}
/* The row has no box of its own now, so the rule goes on its cells. */
.sh-row > * {{ padding: 8px 0; border-bottom: 1px solid {color("surface-variant")}; }}
.sh-row:last-child > * {{ border-bottom: none; }}
.sh-time {{ font-size: 12px; color: var(--sh-muted); }}
.sh-actor {{ font-size: 12px; color: var(--sh-muted); }}
.sh-text {{ font-size: 14px; }}
.sh-row[data-quiet="1"] .sh-text {{ color: var(--sh-muted); }}
/* `max-content` sizes the column to the longest tag and `stretch` makes every
   chip fill it, so the chips read as one column and the text beside them all
   starts at the same x. Sized to the content, not to a guessed pixel width —
   that was the earlier mistake, a CONFIRMED-wide well around the word TOOL. */
.sh-tag {{
  font-size: 11px; font-weight: 600; letter-spacing: 0.04em;
  border-radius: 4px; padding: 3px 8px; white-space: nowrap;
  justify-self: stretch; text-align: center;
}}
{tag_rules}

/* Metric tiles. Same restraint as the cards: one neutral surface, with the
   tone on a left edge and on the value — a full coloured outline around a big
   box is a lot of colour for two numbers. */
.sh-metric {{
  background: var(--sh-container); border: 1px solid var(--sh-outline);
  border-left: 3px solid var(--sh-outline);
  border-radius: 10px; padding: 14px 16px;
}}
.sh-metric[data-tone="error"] {{ border-left-color: var(--sh-error); }}
.sh-metric[data-tone="secondary"] {{ border-left-color: var(--sh-secondary); }}
.sh-metric[data-tone="tertiary"] {{ border-left-color: var(--sh-tertiary); }}
.sh-metric[data-tone="error"] .sh-metric-value {{ color: var(--sh-error); }}
.sh-metric[data-tone="secondary"] .sh-metric-value {{ color: var(--sh-secondary); }}
.sh-metric[data-tone="tertiary"] .sh-metric-value {{ color: {color("on-tertiary-container")}; }}
.sh-metric-label {{
  font-family: var(--sh-mono); font-size: 10px; font-weight: 600;
  letter-spacing: 0.06em; color: var(--sh-muted);
}}
.sh-metric .sh-metric-value {{
  font-family: var(--sh-mono); font-size: 18px; font-weight: 600;
  line-height: 1.3; margin-top: 7px;
}}
.sh-metric .sh-metric-note {{
  font-family: var(--sh-sans); font-size: 12px; font-weight: 400;
  color: var(--sh-muted); margin-top: 8px;
}}

/* Chips. Short label only; the evaluator's full wording is the tooltip. */
.sh-chip {{
  display: inline-block; font-family: var(--sh-mono); font-size: 11px;
  font-weight: 600; border-radius: 4px; padding: 3px 8px; margin: 0 6px 6px 0;
  border: 1px solid transparent; cursor: default;
}}
.sh-chip[data-ok="1"] {{
  background: transparent; color: {color("on-tertiary-container")};
  border-color: {color("tertiary")};
}}
.sh-chip[data-ok="0"] {{
  background: transparent; color: var(--sh-error); border: 1px solid var(--sh-error);
}}

/* Streamlit's own widgets, pulled onto the palette. */
.stButton > button {{
  font-family: var(--sh-mono); font-size: 12px; font-weight: 600;
  border-radius: 8px; height: 40px; border: 1px solid var(--sh-outline);
}}

/* The Run button is the one Beacon Amber fill on the page. Two corrections
   are needed and both are invisible without looking at the rendered pixels:
   Streamlit darkens `primaryColor` to #CD7E1D for its own button theme, and
   the broad colour rule above puts on-surface ink on it — DESIGN.md says
   Night Harbor text and "do not put amber text on amber". Disabled keeps
   Streamlit's neutral, which DESIGN.md also asks for ("not a washed amber").

   The label sits in a child element that the broad rule colours directly, so
   inheritance from the button is never consulted — the descendant selector is
   what actually puts Night Harbor ink on the amber. */
[data-testid="stBaseButton-primary"]:not(:disabled),
[data-testid="stBaseButton-primary"]:not(:disabled) * {{
  color: {color("on-primary")};
}}
[data-testid="stBaseButton-primary"]:not(:disabled) {{
  background: var(--sh-primary); border-color: var(--sh-primary);
}}
[data-testid="stBaseButton-primary"]:not(:disabled):hover,
[data-testid="stBaseButton-primary"]:not(:disabled):hover * {{
  color: {color("on-secondary")};
}}
[data-testid="stBaseButton-primary"]:not(:disabled):hover {{
  background: var(--sh-secondary); border-color: var(--sh-secondary);
}}
div[data-testid="stDataFrame"] {{ border: 1px solid var(--sh-outline); border-radius: 10px; }}
</style>"""


def config_toml() -> str:
    """`.streamlit/config.toml`, so no default blue survives the first paint."""
    return f"""# Generated from DESIGN.md front matter by shift/ui/theme.py.
# The CSS in theme.css() does the real work; this only stops Streamlit's own
# default palette showing for the instant before that CSS arrives.
[theme]
base = "dark"
primaryColor = "{color("primary")}"
backgroundColor = "{color("surface")}"
secondaryBackgroundColor = "{color("surface-container")}"
textColor = "{color("on-surface")}"
font = "sans serif"

[browser]
gatherUsageStats = false
"""
