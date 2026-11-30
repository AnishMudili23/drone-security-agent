# Operations console: design system

Every screen is built only from the tokens and components below. New UI reuses them, and doesn't invent
one-off styles.

## Visual language

- **Surfaces:** body `#1a1a1a`, panels `#202020`, hairlines white at 5%, dotted `#3d3d3d` dividers.
  Square corners and no shadows.
- **Type:** Lora at regular weight with -0.02em tracking for headlines, with one italic orange word. Geist
  Mono 12–13 px uppercase for eyebrows, buttons and numbers. Geist Sans for body text (`#d6d6d6`).
  All three are free, open-licence fonts bundled with `@fontsource/*` so the console works offline.
- **Accent:** orange. Primary buttons are filled orange with white text, 12 px / 600 / 0.08em.

**Chosen for accessibility:** white text on the more common `#d95b28` orange is
3.8:1 and fails WCAG AA for 12 px text. So the button fill is `#c4501f` (4.65:1), and orange *text* uses
`#e0652f`, which passes on every surface.

## Tokens (`src/styles/index.css`, Tailwind v4 `@theme`)

Token names describe roles, not hues, so the palette can change without renames.

| Group | Token | Value | Use |
|---|---|---|---|
| Surface | `canvas` | `#1a1a1a` | page background (with a faint 32 px grid) |
| | `sidebar` | `#141414` | navigation rail |
| | `panel` | `#202020` | panels (= the reference's 60% `#242424` over the page) |
| | `raised` | `#232323` | row hover, raised |
| | `line` | `#2e2e2e` | panel hairlines, table rules |
| | `line-strong` | `#3d3d3d` | dotted section dividers, inputs, outline buttons |
| Text | `fg` | `#f0f0f0` | headings, values |
| | `fg-2` | `#d6d6d6` | body text |
| | `muted` | `#999999` | secondary text |
| | `ink` | `#111111` | text on light fills (ok / critical buttons and badges) |
| Accent | `brand` | `#e0652f` | orange text: eyebrows, numbers, index numbers, active nav, focus ring, the italic headline word |
| | `brand-fill` / `brand-fill-hover` | `#c4501f` / `#b84a1d` | primary button and active-tab fill (white text) |
| | `flare` | `#72a899` | emerald secondary accent |
| Status (reserved) | `sev-critical` `sev-high` `sev-medium` `sev-low` `sev-info` `ok` | `#f65d74` `#e8723a` `#d9a441` `#6f9cc7` `#999999` `#00d294` | severity and outcomes only, **always with an icon + text label** |
| Type | `font-display` | Lora 400 | headlines, sentence case, end with a full stop; `<em>` gives the italic orange accent |
| | `font-mono` | Geist Mono | labels, numbers, ids, timestamps, buttons |
| | `font-sans` | Geist Sans | body text, table cells |
| Elevation | `shadow-*` | `none` | flat, like the reference (names kept for compatibility) |

**Spacing:** Tailwind's 4 px scale. Sections are `gap-6`, page gutters `px-4 sm:px-8`, max width 1400 px.
**Grid:** a single column on phones; `xl:` two-column splits (e.g. `1.4fr / 1fr`) for primary vs. context.
**Borders:** always 1 px. Section and card-header dividers are dotted `line-strong`.
**Radius:** always 0.

## Components (`src/components/ui`)

| Component | Variants | Rules |
|---|---|---|
| `Button` | `primary` (orange fill, white text), `secondary` (outline), `approve`, `danger`, `ghost`; `sm/md/lg` | flat, 1 px border, uppercase mono 12 px / 600 / 0.08em |
| `Card` + `CardHeader` + `CardBody` | `dark`, `light` (emphasis: orange hairline), `flat`, `alert` | the header is an orange index number + " / " + uppercase label + an optional right slot, over a dotted rule |
| `PageHeader`, `Display`, `Eyebrow`, `SectionTitle` | `size`: `hero` (Operations only) / `page` (default, compact) | every page opens with a ■ eyebrow, then the display headline, then a one-line lede |
| `SeverityBadge`, `StatusBadge`, `Tag` | | severity = icon + label + colour, never colour alone |
| `Stat` | accent `critical` / `ok` (default orange) | KPI tile: orange mono number, uppercase label, sub-line |
| `Table`, `Th`, `Tr`, `Td` | | mono uppercase headers, hover row |
| `Modal` | | flat, hairline frame; Esc or a backdrop click closes it |
| `PageTransition`, `Rise` | | the only motion primitives |

**Domain components** (`src/components`):
- `SiteMap`: a zone board. One tile per zone, ordered north → south and west → east, with restriction
  hatching, alert count and the drone marker.
- `FrameView`: the frame with YOLO boxes, tracking ids, and a drone-feed HUD.
- Also `AgentGraph`, `AgentTimeline`, `ApprovalPanel` and `Markdown`.

## Motion

Motion is purposeful only:
- pages rise in once (220 ms);
- list items stagger by 35 ms;
- the agent graph draws the edges in the order the agents actually ran;
- the pending human step pulses;
- toasts slide in.

`prefers-reduced-motion` disables all of it. Charts don't animate, so values are never caught mid-tween.

## Data and charts

Every chart is single-series, with no dual axes; battery and altitude get separate charts. Bars are flat
orange and square-cornered, and the axes are muted. Text never takes a series colour.

## Accessibility

- `:focus-visible` shows a 3 px orange outline.
- Icon-only buttons have an `aria-label`.
- The agent timeline and graph carry text equivalents.
- **Contrast** (WCAG ratios, computed from the token hex values; all pass AA at 4.5:1):

  | Text | Background | Ratio |
  |---|---|---|
  | `fg` | `panel` | 14.3:1 |
  | `fg-2` | `canvas` | 12.0:1 |
  | `muted` | `panel` | 5.7:1 |
  | `brand` | `canvas` | 5.0:1 |
  | `brand` | `panel` | 4.7:1 |
  | `brand` | `raised` | 4.54:1 |
  | white | `brand-fill` | 4.65:1 |
  | `ink` | `ok` | 9.6:1 |
  | `ink` | `critical` | 6.1:1 |
  | `critical` | `panel` | 5.2:1 |
  | `high` | `panel` | 5.4:1 |
  | `medium` | `panel` | 7.2:1 |
  | `low` | `panel` | 5.6:1 |

## Later additions

- **Paper surface** (`tone="paper"`, tokens `paper`, `paper-fg`, `paper-body`, `paper-line`, `brand-ink`): a light
  `#f5f5f7` band, used for documents and summaries (Reports, the Operations "Today"
  line). Orange text on paper uses `brand-ink` `#b84a1e` (4.78:1); plain `#d95b28` is only 3.5:1 there.
- **Dot-grid background** instead of the line grid.
- **Layered architecture diagram** (`SystemStack`, Agent intelligence): a stacked-layer diagram
  filled with this system's own layers and a live backend count per layer.
- Fixed while doing this: report headings were ink on a dark panel (styled for a paper card that no longer
  existed) and nearly invisible.
