---
version: alpha
name: Meridian Shift
description: Night-watch incident room. Night-green surfaces, amber beacon for action, lamp yellow for attention.
colors:
  primary: "#E6A351"
  on-primary: "#0E1A14"
  primary-container: "#3D2A12"
  on-primary-container: "#F6D7A8"
  secondary: "#F0C14B"
  on-secondary: "#1A1408"
  secondary-container: "#3A2E0C"
  on-secondary-container: "#F8E7B0"
  tertiary: "#2D6A52"
  on-tertiary: "#E8F5EE"
  tertiary-container: "#16382C"
  on-tertiary-container: "#B7D9C8"
  surface: "#0C1612"
  surface-container: "#14241C"
  surface-variant: "#1A2E24"
  on-surface: "#E8EEE6"
  on-surface-variant: "#A8B8AE"
  outline: "#3D5A4C"
  error: "#E07A5F"
  on-error: "#1A0C08"
  error-container: "#3A1C14"
  on-error-container: "#F5C4B6"
  neutral: "#8A9A90"
typography:
  headline-display:
    fontFamily: JetBrains Mono
    fontSize: 40px
    fontWeight: 700
    lineHeight: 1.1
    letterSpacing: -0.03em
  headline-lg:
    fontFamily: JetBrains Mono
    fontSize: 28px
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: -0.02em
  headline-md:
    fontFamily: JetBrains Mono
    fontSize: 20px
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: -0.01em
  body-lg:
    fontFamily: IBM Plex Sans
    fontSize: 18px
    fontWeight: 400
    lineHeight: 1.5
  body-md:
    fontFamily: IBM Plex Sans
    fontSize: 16px
    fontWeight: 400
    lineHeight: 1.5
  body-sm:
    fontFamily: IBM Plex Sans
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.45
  label-lg:
    fontFamily: JetBrains Mono
    fontSize: 13px
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: 0.08em
  label-md:
    fontFamily: JetBrains Mono
    fontSize: 12px
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: 0.06em
  label-sm:
    fontFamily: JetBrains Mono
    fontSize: 11px
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: 0.04em
rounded:
  none: 0px
  sm: 4px
  md: 8px
  lg: 10px
  xl: 16px
  full: 9999px
spacing:
  xs: 4px
  sm: 8px
  md: 16px
  lg: 24px
  xl: 32px
  gutter: 16px
  margin: 24px
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    typography: "{typography.label-md}"
    rounded: "{rounded.md}"
    padding: 12px
    height: 40px
  button-primary-hover:
    backgroundColor: "{colors.secondary}"
    textColor: "{colors.on-secondary}"
  button-secondary:
    backgroundColor: "{colors.surface-container}"
    textColor: "{colors.on-surface}"
    typography: "{typography.label-md}"
    rounded: "{rounded.md}"
    padding: 12px
    height: 40px
  input:
    backgroundColor: "{colors.surface-variant}"
    textColor: "{colors.on-surface}"
    rounded: "{rounded.md}"
    padding: 12px
    height: 40px
  card:
    backgroundColor: "{colors.surface-container}"
    textColor: "{colors.on-surface}"
    rounded: "{rounded.lg}"
    padding: 12px
  card-idle:
    backgroundColor: "{colors.surface-container}"
    textColor: "{colors.on-surface-variant}"
  card-working:
    backgroundColor: "{colors.primary-container}"
    textColor: "{colors.on-primary-container}"
  card-waiting:
    backgroundColor: "{colors.secondary-container}"
    textColor: "{colors.on-secondary-container}"
  card-done:
    backgroundColor: "{colors.tertiary-container}"
    textColor: "{colors.on-tertiary-container}"
  card-error:
    backgroundColor: "{colors.error-container}"
    textColor: "{colors.on-error-container}"
  chip:
    backgroundColor: "{colors.tertiary}"
    textColor: "{colors.on-tertiary}"
    typography: "{typography.label-sm}"
    rounded: "{rounded.sm}"
    padding: 4px
  feed:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.on-surface}"
    rounded: "{rounded.lg}"
    padding: 12px
  metric:
    backgroundColor: "{colors.surface-variant}"
    textColor: "{colors.on-surface}"
    rounded: "{rounded.md}"
    padding: 16px
---

# Meridian Shift

## Overview

An on-call incident room for a fictional exchange, not a marketing site. The UI should feel like a night watch: dark harbor water, a single lamp, no chrome.

Personality is **calm, dense, operational**. The operator scans the board, then the feed. Target surfaces: the Proposta and the Streamlit replay UI (`shift/ui/`). Same palette in both.

Mood: a harbour at night. Dark green is the world. Amber is the beam — the only color that asks for a click. Lamp yellow is attention (waiting, approval). Kelp green is done. Coral is failure. Never invent a fourth accent (no sky blue, no purple, no navy).

## Colors

Night Harbor (`surface`) is the page. Cards sit one step lighter (`surface-container`). Text is warm off-white (`on-surface`), never pure white.

- **Primary — Beacon Amber (`#E6A351`):** the sole driver for primary actions, the working agent pulse, and the Run button. One primary CTA per view.
- **On-primary (`#0E1A14`):** ink on amber buttons. Do not put amber text on amber.
- **Secondary — Lamp Yellow (`#F0C14B`):** waiting, approval needed, caution. Not a second CTA.
- **Tertiary — Kelp (`#2D6A52`):** recovered, done, “Deve” chips. Success is green, never the amber.
- **Surface — Night Harbor (`#0C1612`):** page background.
- **On-surface (`#E8EEE6`):** body and titles.
- **On-surface-variant (`#A8B8AE`):** captions, unused cards, timestamps.
- **Outline (`#3D5A4C`):** 1px borders. No grey imported from a default Streamlit theme.
- **Error — Coral (`#E07A5F`):** refusals, invalid contracts, failed checks. Warm, not alarm-red.
- **Neutral (`#8A9A90`):** disabled and unused.

Seat cards map 1:1: idle → outline/neutral, working → primary, waiting → secondary, done → tertiary, error → error, unused → 40% opacity on idle.

## Typography

Two families only. **JetBrains Mono** for the operational voice (titles, labels, ids, clock, TOOL/ACTION tags). **IBM Plex Sans** for sentences (brief, feed body, helper text).

- **Headlines:** JetBrains Mono, bold, tight tracking. Page title and case names.
- **Body:** IBM Plex Sans, 14–16px. Feed messages and explanations.
- **Labels:** JetBrains Mono, 11–13px, slight letter-spacing. Status, sim clock (`10h12`), component ids (`settlement-1`, `CHG-5102`). Quote ids exactly; never restyle them as display type.

Do not introduce a third family (no Inter, no system-ui as a design choice). Fallback stacks may include `ui-monospace, Menlo, Consolas` and `ui-sans-serif, system-ui`.

## Layout

Wide Streamlit page. Title left, compact “What to try” control right. Main column is the incident room: case picker + Run on one row, then a **flex row of agent cards**, then the message feed, then metrics / Deve–Não / Every run table.

8px spacing scale. Card gap 10–16px. Feed max-height ~340px, scroll inside the feed, not the whole page if possible. Desktop-first; do not design a marketing hero or a centered 640px column.

Density over whitespace. An operator should see every agent card and the latest feed lines without scrolling past the fold on 1440px.

## Elevation & Depth

Flat, tonal. Hierarchy is **fill + 1px outline**, not drop shadows.

- Page: `surface`.
- Cards and feed: `surface-container`, border `outline`.
- Working card: `primary-container` fill and a 3px outer ring in Beacon Amber at low opacity (the only glow allowed).
- Waiting card: the same ring in Lamp Yellow.
- Error card: Coral border, no glow.
- No modal glass, no 24px blur, no lift-on-hover.

## Shapes

Slightly rounded ops panels: **10px** on cards and the feed (`rounded.lg`), **8px** on buttons and inputs (`rounded.md`), **4px** on chips and feed tags (`rounded.sm`). No pills on primary actions. No mixed sharp/round in one view.

## Components

**Primary button.** Beacon Amber fill, Night Harbor text, 40px tall. One per view. Disabled is neutral, not a washed amber.

**Secondary button.** Surface-container fill, on-surface text, same radius. Copy log, reject, non-destructive.

**Agent cards.** One card per seat (Lead, Triage, Resolver). A further card for **code** uses the same idle/error language — it is not an agent. It is where a control refusal lands, and there are five controls to attribute: the report contract, the evidence gate, the authority gate, the gateway and a server's own scopes. Name in JetBrains Mono, role caption in IBM Plex Sans, status row with an 8px dot. Activity text max ~4 lines.

**Feed.** Night Harbor well. Each row: sim clock (5-char `HH:MM`), who → whom, optional tag, text. Tags, nine, matching `theme.Tag`: TOOL and MEMORY (neutral), CONTRACT (surface-variant), ACTION (amber container), CONFIRMED (kelp), REJECTED and FAILED (coral), OPEN and GAP (lamp yellow). Tool and memory rows are quieter (on-surface-variant).

**Metrics.** Two tiles: what the arm reported against what the world is. A false "resolved" uses error; recovered-but-cause-left uses secondary.

**Chips.** Kelp for a check that passed. Coral outline for one that failed. Never rainbow.

**Inputs.** Surface-variant fill, 1px outline, no inner shadow.

**Tables.** Same surface as the feed. Header labels in JetBrains Mono. No striped pastel rows.

## Do's and Don'ts

- Do keep the page Night Harbor and put Beacon Amber only on the main action and the working seat.
- Do map seat status to primary / secondary / tertiary / error as specified — never to default Streamlit blue.
- Do set JetBrains Mono on ids, clocks, and status; IBM Plex Sans on prose.
- Do show each check's verdict in kelp and coral, not as generic green/red.
- Don't use navy, sky blue, purple, or pure white as brand color.
- Don't add another seat card with a new accent.
- Don't use heavy shadows, gradients, or glassmorphism.
- Don't mix rounded pills with 10px cards.
- Don't restyle `meridian/`.
