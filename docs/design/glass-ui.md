# Glass UI design for the paper trading dashboard

A frosted glass, single hue teal look for `python -m paper_agents dashboard`, based on the "Glass UI" reference image. Tokens live in [`glass-tokens.css`](glass-tokens.css). The working prototype is [`glass-prototype.html`](glass-prototype.html) (open it in a browser, it uses sample data and needs no network).

## 1. Principles

1. **One hue.** Everything is teal. Hierarchy comes from lightness, blur depth and glow.
2. **Layered glass.** Background blobs, a frosted shell, then frosted tiles on top. Each layer is a little lighter and sharper.
3. **Glow means data.** The bright cyan accent is reserved for numbers, lines and bars. Chrome stays muted.
4. **Calm numbers.** Thin weight numerals, small uppercase labels, lots of space.
5. **Readable first.** The shell is darker than the reference image so body text passes WCAG AA (about 7:1 for primary ink, 4.5:1 or better for muted ink).

## 2. Color

| Token | Value | Use |
| --- | --- | --- |
| `--bg-top` / `--bg-bottom` | `#cdeee9` / `#8fcfc7` | Page backdrop gradient |
| `--blob-1..3` | `#5fd6c8`, `#2f8f86`, `#b8f3ea` | Blurred shapes behind the glass, so the blur has something to show |
| `--shell-from` / `--shell-to` | teal at 78% / 86% opacity | Main card |
| `--glass` / `--glass-strong` | white at 7% / 12% | Tiles, hovered tiles |
| `--glass-sunken` | deep teal at 28% | Inputs, chart wells, table rows |
| `--stroke` / `--stroke-strong` | mint at 22% / 38% | 1px hairline borders |
| `--ink`, `--ink-2`, `--ink-3` | `#effffc` at 100 / 78 / 58% | Primary, secondary, caption text |
| `--teal-50..700` | 8 step scale | Charts and series |
| `--accent` | `#5fe8d6` | Glow accent |

### Gains, losses and status without a second hue

| Meaning | Treatment |
| --- | --- |
| Gain | `--gain` (bright teal), `▲`, `+` sign |
| Loss | `--loss` (desaturated slate teal), `▼`, `−` sign |
| Healthy agent | Solid glowing dot + "OK" |
| Stale agent | Hollow ring dot + "Stale" |
| Failed agent | Ring dot with slash pattern, "Error", and the tile moves into the alert strip |

Color is never the only signal: every state also has a symbol and a word.

### Series (agents)

| Agent | Color | Line style |
| --- | --- | --- |
| Weather | `--teal-100` | solid |
| BTC Swing | `--teal-300` | solid, glow |
| Data Release | `--teal-400` | solid |
| BTC ratchet test | `--teal-200` | dashed (comparison only) |

Line labels sit at the end of each line, so a legend is not needed.

## 3. Surfaces

| Token | Value |
| --- | --- |
| Shell blur | `backdrop-filter: blur(28px) saturate(140%)` |
| Tile blur | `blur(18px)` |
| Border | `1px solid var(--stroke)`, top edge `--stroke-strong` for a lit edge |
| Sheen | Diagonal `--sheen` gradient on the shell, pointer events off |
| Shadow | `--shadow-shell` under the shell only. Tiles have no shadow |
| Radius | 22px shell, 14px tiles, pill for inputs and badges |

## 4. Layout

Bento grid inside the shell, 12 columns, 14px gaps.

```
┌ Top bar: wordmark · search · "Paper only" badge · updated time · icons ─────┐
├ Hero P&L (8 col) ───────────────────────┬ Health (4 col) ──────────────────┤
├ Agent tile │ Agent tile │ Agent tile │ Ratchet tile   (3 col each)         ┤
├ Cumulative P&L chart (8 col) ───────────┬ Calibration ring + bins (4 col) ──┤
├ Open positions (8 col) ─────────────────┬ City calibration (4 col) ─────────┤
├ Weather watch list (6 col) ─────────────┬ Recent trades (6 col) ────────────┤
└──────────────────────────────────────────────────────────────────────────────┘
```

Below 900px it collapses to one column in the same order.

## 5. Typography

| Role | Size / weight | Notes |
| --- | --- | --- |
| Hero number | 44px / 300 | Tabular numerals |
| Tile number | 28px / 300 | Tabular numerals |
| Body / tables | 14px / 400 | |
| Labels | 12px / 500 | Uppercase, 0.06em tracking, `--ink-2` |
| Captions | 11px / 400 | `--ink-3` |

Font stack: Inter, then SF Pro, then system sans. `font-variant-numeric: tabular-nums` on every number so columns line up.

## 6. Components

| Component | Built from |
| --- | --- |
| Top bar | Wordmark, pill search (`--glass-sunken`, glowing dot), outline icons at 1.5px stroke |
| Hero tile | Net P&L, return %, progress bar of open exposure vs the 15% cap, three sub stats |
| Health tile | One row per agent: status dot, name, last run age |
| Agent tile | Name, status, net P&L with arrow, win rate, closed and open counts, sparkline |
| Line chart | 1.75px lines, 3px dots at each close, faint vertical gridlines, dashed zero line |
| Ring gauge | Overall hit rate vs average model probability, two concentric arcs |
| Calibration bins | Paired thin bars per bin (model vs actual) |
| Progress bar | 4px track in `--glass-sunken`, glowing fill |
| City steps | 7 dot stepper per city, filled dots = days checked |
| Table | No vertical rules, sunken row on hover, numbers right aligned |
| Badge | Pill outline, `--stroke-strong` |

## 7. Motion

Hover lifts a tile to `--glass-strong` over 150ms. Lines draw in once on load (600ms). Everything respects `prefers-reduced-motion`.

## 8. In the real dashboard

`paper_agents/dashboard.py` now renders this design with the tokens inlined, so `data/dashboard.html` stays a single static file with no external requests. The search pill filters the tables on the page, and the reload button refreshes it. The prototype here keeps sample data for design work.
