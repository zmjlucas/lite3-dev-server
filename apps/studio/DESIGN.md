# Lite3 Studio — Design System (`DESIGN.md`)

> Canonical visual, typographic, layout, and safety design contract for `apps/studio` (Tauri 2 + React 19 + Dockview 8 + vanilla layered CSS). Modeled after the `VoltAgent/awesome-design-md` structure so humans and agents build against one coherent standard.

---

## 1. Visual Theme & Philosophy

Lite3 Studio is a precision desktop robotics workstation for monitoring and operating the Lite3 quadruped robot, its 5-DOF R5 arm, four live optical camera streams, motion sequences, and recorded playback sessions.

Its aesthetic synthesizes three deliberate north stars:

1. **Linear (2024 UI)** — Low-noise, perceptually uniform neutral surfaces with zero blue cast, hairline borders, quiet collapsible left navigation, crisp `12.5px` information density, and keyboard-first navigation (`Cmd+K` / `Ctrl+K`).
2. **Adobe Premiere Pro Workspaces** — A single unified `44px` top header with a persistent horizontal workspace preset strip (`Monitor | Control | Teach | Review`), tight `3px` recessed Dockview gutters, unmistakable active-group Cobalt focus borders, an always-dark optical camera stage, and compact transport controls.
3. **Swiss Minimalism (International Typographic Style)** — Strict `4px` grid discipline, sharp/micro-rounded geometry (`3px–8px`), strong typographic hierarchy with global `tabular-nums`, and achromatic chrome where chromatic color exists **only** for functional signal.

**Default Theme:** Light (*Swiss precision paper*) is the default (`lite3.theme` falls back to `"light"`). Dark (*Linear carbon*) is a first-class matched counterpart built on the exact same OKLCH token architecture.

**Technical Restraints:** Zero CSS frameworks, zero bundled custom webfonts, zero decorative gradients, zero glassmorphism, zero glow effects, and zero drop-shadow cards inside the Dockview grid.

---

## 2. Color System (OKLCH, Achromatic Chrome + Strict Functional Semantics)

All structural surfaces use near-zero chroma (`0.001–0.008` around hue `260`) so the workspace remains pure and calm. Chromatic color is strictly partitioned so interactive focus, healthy telemetry, active physical control, caution, and emergency stop never visually collide.

### 2.1 Surface, Border, Text & Chrome Tokens

| Token | Role | Light (Default) | Dark |
|---|---|---|---|
| `--bg-canvas` | Recessed Dockview gutter & Home backdrop | `oklch(0.955 0.002 260)` (`#f0f0f2`) | `oklch(0.145 0.004 260)` (`#0a0a0c`) |
| `--bg-chrome` | TopBar, Sidebar, StatusBar | `oklch(0.975 0.001 260)` (`#f7f7f8`) | `oklch(0.175 0.004 260)` (`#101114`) |
| `--bg-panel` | Panel interior & primary cards | `oklch(1 0 0)` (`#ffffff`) | `oklch(0.205 0.005 260)` (`#16171b`) |
| `--bg-surface` | Quiet input fills, secondary buttons, subtle table bands | `oklch(0.965 0.002 260)` (`#f4f4f6`) | `oklch(0.245 0.006 260)` (`#1f2127`) |
| `--bg-hover` | Interactive hover surface | `oklch(0.935 0.003 260)` (`#eaecef`) | `oklch(0.285 0.007 260)` (`#282a31`) |
| `--border-subtle` | Inner hairline dividers, table row rules | `oklch(0.915 0.003 260)` (`#e4e5e8`) | `oklch(0.265 0.006 260)` (`#24262d`) |
| `--border-default` | Panel edges, control borders, chrome seams | `oklch(0.865 0.004 260)` (`#d3d5da`) | `oklch(0.320 0.007 260)` (`#31343d`) |
| `--border-strong` | Hover control border, active separators | `oklch(0.750 0.005 260)` (`#adb0b8`) | `oklch(0.430 0.008 260)` (`#4c505c`) |
| `--text-primary` | Primary copy, values, active tab labels | `oklch(0.180 0.005 260)` (`#111214`) | `oklch(0.945 0.003 260)` (`#ededf0`) |
| `--text-secondary` | Field labels, subheadings | `oklch(0.400 0.006 260)` (`#494c54`) | `oklch(0.770 0.006 260)` (`#b3b6c0`) |
| `--text-muted` | Metadata, units, inactive tabs, hints | `oklch(0.530 0.006 260)` (`#6d717c`) | `oklch(0.675 0.007 260)` (`#94979b`) |
| `--primary-bg` | Primary CTA fill (Swiss monochrome ink / ivory) | `oklch(0.180 0.005 260)` (`#111214`) | `oklch(0.945 0.003 260)` (`#ededf0`) |
| `--primary-hover` | Primary CTA hover | `oklch(0.280 0.005 260)` (`#282a2f`) | `oklch(1 0 0)` (`#ffffff`) |
| `--primary-fg` | Primary CTA text | `oklch(0.990 0 0)` (`#fcfcfd`) | `oklch(0.155 0.005 260)` (`#0d0e11`) |

### 2.2 Semantic Signal & Optical Stage Tokens

| Token | Meaning | Light | Dark |
|---|---|---|---|
| `--focus` | **Signal Cobalt** — focus ring, active Dockview group highlight, selected item/slider, telemetry plot stroke | `oklch(0.530 0.195 258)` (`#1d63dc`) | `oklch(0.680 0.165 255)` (`#5b9bff`) |
| `--focus-soft` | Subtle cobalt wash (selected step/option/edited target) | `oklch(0.945 0.030 258)` | `oklch(0.265 0.055 255)` |
| `--ok` | **Emerald** — live feed, balanced posture, healthy connection, compatible protocol | `oklch(0.460 0.145 155)` (`#006e30`) | `oklch(0.720 0.150 155)` (`#3dd68c`) |
| `--ok-soft` | Subtle emerald wash | `oklch(0.945 0.035 155)` | `oklch(0.245 0.045 155)` |
| `--lease` | **Amber-Orange** — active physical control lease (`Controlling`), armed keyboard drive pad | `oklch(0.500 0.170 48)` (`#ab3700`) | `oklch(0.740 0.165 55)` (`#f59b38`) |
| `--lease-soft` | Subtle lease wash | `oklch(0.950 0.040 55)` | `oklch(0.265 0.055 52)` |
| `--warn` | **Amber** — stale sample, version diff, unsaved file, caution | `oklch(0.480 0.140 76)` (`#894e00`) | `oklch(0.790 0.140 82)` (`#e8b84b`) |
| `--warn-soft` | Subtle amber wash | `oklch(0.960 0.040 82)` | `oklch(0.265 0.045 78)` |
| `--danger` | **Signal Red** — E-STOP, latched stop, error, Live Jog, active recording | `oklch(0.520 0.210 24)` (`#c82333`) | `oklch(0.690 0.195 22)` (`#ff6b6b`) |
| `--danger-solid` | Solid E-STOP / danger button fill | `oklch(0.510 0.215 24)` (`#c72232`) | `oklch(0.540 0.210 24)` (`#d42c3c`) |
| `--danger-hover` | E-STOP / danger button hover | `oklch(0.450 0.205 24)` (`#a81927`) | `oklch(0.600 0.210 24)` (`#e63948`) |
| `--danger-soft` | Alert strip, disabled E-STOP, armed Live Jog wash | `oklch(0.955 0.030 24)` | `oklch(0.245 0.060 22)` |
| `--stage-bg` | **Always-dark optical camera stage** (both themes) | `#0b0c0e` | `#08090b` |
| `--stage-grid` | Subtle technical reticle/dot on empty camera stage | `#1c1f26` | `#191c22` |

### 2.3 Elevation, Scrollbar & Launch Background

- `--shadow`: `0 10px 30px oklch(0 0 0 / 0.10), 0 1px 3px oklch(0 0 0 / 0.06)` (Light) · `0 16px 48px oklch(0 0 0 / 0.52), 0 2px 6px oklch(0 0 0 / 0.32)` (Dark). Used **only** for floating overlays (`dialog`, popovers, dropdown menus, `Cmd+K`, toasts) — never inside Dockview panels.
- `--backdrop`: `oklch(0 0 0 / 0.35)` (Light) · `oklch(0 0 0 / 0.60)` (Dark).
- `--scrollbar`: `oklch(0.760 0.005 260)` (Light) · `oklch(0.410 0.007 260)` (Dark).
- Tauri native window `backgroundColor` (`apps/studio/src-tauri/tauri.conf.json`): `#f0f0f2` (matches Light `--bg-canvas` to prevent launch flash).

### 2.4 Backward-Compatible Legacy Aliases

`src/palette.css` maps legacy tokens (`--bg`, `--panel`, `--bar`, `--sidebar`, `--tabs`, `--surface`, `--line`, `--text`, `--label`, `--muted`, `--accent`, `--selected`, `--primary`, `--primary-text`, `--alert-bg`, `--alert-line`, `--control-line`, `--control-hover`, `--control-hover-line`, `--camera-view`, `--camera-dot`) onto the canonical OKLCH tokens across `:root, [data-theme="light"], [data-theme="dark"]` (so nested theme previews resolve against their own scope). New and migrated code should always reference canonical tokens directly.

---

## 3. Typography Rules (OS Native)

- **Sans stack:** `-apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif`
- **Mono stack:** `ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace`
- **Global numeric alignment:** `font-variant-numeric: tabular-nums;` is set on `:root` and reinforced on telemetry tables, coordinates, angles, FPS/latency counters, and timecodes so live numbers never jitter horizontally.

| Role | Size | Weight | Tracking | Line Height | Style Notes |
|---|---|---|---|---|---|
| Home Display (`h1`) | `22px` | `650` | `-0.03em` | `1.2` | `--text-primary` |
| Dialog / Section Title (`h2`) | `14px` | `620` | `-0.015em` | `1.3` | `--text-primary` |
| Swiss Micro-Label (`h3`, `th`, group labels) | `10.5px` | `600` | `+0.07em` | `1.3` | `uppercase`, `--text-muted` |
| Body & Standard Controls | `12.5px` | `450` (`520` buttons) | `0` | `1.35` | Default workstation density |
| Compact Chrome (tabs, status bar, badges, metadata) | `11px`–`12px` | `450`–`560` | `0` | `1.2`–`1.4` | Tight horizontal chrome |
| Mono Telemetry & Code (`pre`, `code`, `.mono`) | `11.5px`–`12px` | `400`–`500` | `0` | `1.45` | `tabular-nums` |
| Keyboard Shortcut Pills (`<kbd>`) | `10.5px` | `550` | `0` | `1.4` | Mono, `--bg-surface`, `1px` border |
| KPI Numerals (orientation, live plot value) | `16px`–`18px` | `600` | `-0.02em` | `1.15` | Mono or tabular sans |

---

## 4. Spacing, Radii, Control Heights & CSS Layering

### 4.1 Spacing (`4px` Base Grid)
- **Micro-gap:** `2px` (dense icon groups, compact indicators)
- **Tight / Gutter:** `3px` (Dockview panel gutters and outer grid padding)
- **Grid unit:** `4px` (input/button internal padding, compact rows)
- **Standard control gap:** `8px` (button bars, form fields, dropdown triggers)
- **Panel / Section rhythm:** `12px` (panel padding, vertical stack spacing)

### 4.2 Border Radii
- `3px`: Dockview panels (`.dv-groupview`), `.badge`, `<kbd>`
- `4px`: buttons, inputs, textareas, segmented tabs, dropdown option rows, `pre` blocks
- `6px`: dropdown popover menus (`.studio-options`), feedback toasts
- `8px`: modal dialogs, non-modal overlays (`SaveLayout`, `Settings`), `Cmd+K` palette, Home launcher card

### 4.3 Control Heights
- `24px`: compact toolbar/tab-bar icon buttons, StatusBar height
- `28px`: standard buttons, inputs, dropdown triggers, option rows
- `30px` min-height: anchored `E-STOP` button (`--danger-solid` when enabled)
- `32px`: guarded TopBar safety controls (`Take control`, `Stop and release`, `E-STOP`)
- `38px`: primary Home `Connect as viewer` CTA
- `44px`: unified TopBar height (all platforms), collapsed ActivityBar width

### 4.4 CSS Cascade Layers
Declared at the top of `src/studio.css` before all imports:

```css
@layer reset, tokens, base, controls, chrome, workspace, panels, overlays;
```

- `reset` — `box-sizing`, margin resets, `fieldset` reset
- `tokens` — `src/palette.css` (OKLCH Light & Dark custom properties + legacy aliases)
- `base` — `:root` font/color defaults, headings, tables, `kbd`, `pre`, `.badge` variants, layout utilities (`.stack`, `.row`, `.grid2`, `.grid3`, `.panel`, `.empty`)
- `controls` — `src/controls.css`, `src/dropdown.css` (slim scrollbars, `28px` inputs/buttons, `.primary`, `.danger`/`.estop`, custom checkboxes/radios, combobox/options, modal `dialog`)
- `chrome` — TopBar, ActivityBar, StatusBar, `.alert`, `.drive-pad`, responsive chrome breakpoints
- `workspace` — Dockview overrides, tab strips, active-group focus border, sash hover
- `panels` — Individual panel layout & container-query styles
- `overlays` — `CommandPalette`, `SaveLayout`, `Settings`, `Tutorial`, `Toast`

Always respect `@media (prefers-reduced-motion: reduce)` and keep interactive transitions crisp (`100–140ms ease`).

---

## 5. Component & Multi-Panel Dockview Stylings

### 5.1 Controls (`src/controls.css`, `src/dropdown.css`)
- **Standard Button:** `28px` height, `4px` radius, `--bg-surface` fill, `1px solid var(--border-default)`, `--text-primary`, `font-weight: 520`. Hover lifts to `--bg-hover` + `--border-strong`. Active shifts `translateY(1px)`.
- **Primary Button (`.primary`):** Swiss monochrome — `--primary-bg` fill with `--primary-fg` text, zero chromatic hue so Cobalt, Emerald, Amber-Orange, and Signal Red remain reserved for signal.
- **Danger / E-STOP (`.danger`, `.estop`):** Solid `--danger-solid` with white text; `.estop` enforces `min-height: 30px`, uppercase bold tracking (`0.04em`). When disabled (latched/offline), `button.estop:disabled` stays `opacity: 1` with `--danger-soft` fill, `--danger` ink, and hairline red border for immediate legibility.
- **Inputs & Textareas:** `28px` height, `4px` radius, `--bg-panel` fill, `1px solid var(--border-default)`. Hover tightens border to `--border-strong`; focus applies `--focus` border and Cobalt `:focus-visible` outline (`2px solid var(--focus); outline-offset: 1px`). Invalid inputs show `--danger` border.
- **Checkboxes & Radios:** Custom `14px` native-free appearance (`3px` radius / `50%` circle), `--primary-bg` checked fill with `--primary-fg` mark, restored to `appearance: auto` under `forced-colors: active`.
- **Dropdown / Combobox:** `28px` trigger on `--bg-panel`, `6px` popover menu (`padding: 4px`, hairline `--border-default`, `--shadow`), `28px` option rows. Active row uses `--bg-hover`; selected row uses `--focus` text on `--focus-soft`.
- **Badges (`.badge`):** `3px` radius, `11px` compact pill, hairline border. Semantic variants: `.ok` (Emerald), `.warn` (Amber), `.error` (Signal Red), `.lease` (Amber-Orange), `.focus` (Signal Cobalt).
- **Tables:** Hairline `--border-subtle` horizontal rules only (no vertical cell cages), `10.5px` uppercase `--text-muted` headers, right-aligned numeric columns (left-aligned first column), `tabular-nums`.
- **Scrollbars:** Slim `8px` WebKit thumb with `2px` transparent inset padding (`scrollbar-width: thin`).

### 5.2 Shell & Multi-Panel Dockview
- **Unified `44px` TopBar (all platforms):** Left = brand mark + profile pill; Center = segmented preset switcher (`Monitor | Control | Teach | Review`, `⌘1–⌘4`) + `+ Panel ▾` + `Layouts ⋯`; Right = Mode pill + Owner chip + Control action + anchored `E-STOP`. Native macOS `View` menu stays synchronized.
- **Collapsible Linear ActivityBar (`44px` collapsed / `196px` expanded):** Top `⌘K` search trigger; 4 Swiss-grouped sections (`Cameras`, `Control`, `Authoring`, `System`); `4px` open-panel indicator dots (Cobalt when active, muted when backgrounded); bottom utility stack (1-click theme toggle, Settings, collapse/expand).
- **Premiere Dockview Framing (`dockviewTheme`):** `gap: 3`, `padding: 3px` recessed `--bg-canvas` rail. `.dv-groupview` uses `3px` radius, `1px solid var(--border-default)`, `--bg-panel` fill, zero shadow. `.dv-groupview.dv-active-group` highlights unmistakably with `--focus` border and a sharp `2px` Cobalt active tab rule. Tab strip height is `30px` on `--bg-chrome` with a hairline bottom border; sash hover uses `--focus`.
- **StatusBar (`24px`):** `--bg-chrome`, hairline top border, `11.5px` mono/tabular SDK & service versions, protocol mismatch pill, live camera `fps · latency`, busy state, and `Record` trigger (switches to Signal Red pulsing dot when recording).
- **Always-Dark Optical Camera Stage:** Every camera panel (`wide`, `armCamera`, `rgb`, `depth`) renders its media viewport over `--stage-bg` with subtle `--stage-grid` reticle marks regardless of Light or Dark UI theme.

### 5.3 Home Launcher & Ergonomic Overlays
- **Home Launcher:** `44px` header + centered `min(760px, 92%)` 2-column Swiss hairline card (Connect ~55% left | Offline Workbench ~45% right).
- **Command Palette (`Cmd+K` / `Ctrl+K`):** Non-modal `popover="auto"` anchored cleanly below the `44px` TopBar (`top: 56px`), filtering presets, panels, layouts, theme toggle, Settings, and Tutorial. **Never** indexes robot motion, lease actions, stop reset, or E-STOP.
- **Feedback Toasts:** Non-blocking bottom-right stack above the `24px` StatusBar (`2800ms` auto-dismiss, max 3 visible) for routine confirmations only.

---

## 6. Safety Architecture

1. **Ambient `2px` Mode Rail:** Flush along the very top edge of `TopBar` (main and detached popout windows): `transparent` in Viewing/Playback, `var(--lease)` (Amber-Orange) when holding physical control, `var(--danger)` (Signal Red) when E-STOP is latched or interrupted.
2. **Anchored `E-STOP`:** Pinned far right of `TopBar` (and detached headers), `min-height: 30px`, solid `--danger-solid`, `flex-shrink: 0`. Never hides, collapses, wraps, or becomes inert on narrow viewports or under non-modal overlays.
3. **Pinned `.alert` Bar:** Directly below `TopBar`, never floating over `E-STOP`. Styled with a `2px` solid `--danger` left accent bar, `--danger-soft` background, and hairline bottom rule.
4. **Non-Modal Live Overlays:** `SaveLayout` (`<dialog open>`), `CommandPalette` (`popover="auto"`), `Settings` (`popover="auto"`), and the `Tutorial` workspace tour never place a blocking backdrop over `TopBar` / `E-STOP`. Native `showModal()` is reserved exclusively for safety confirmations (`Confirm`, `HostKey`).
5. **Armed Control Borders:**
   - `DogControl` Drive Pad: when keyboard drive is active, perimeter switches to `1.5px solid var(--lease)` with `--lease-soft` wash.
   - `ArmControl` Sticky Footer + Step Buttons: when `Live jog` is enabled, footer gains a `1.5px solid var(--danger)` highlight with `--danger-soft` wash and solid Signal Red `±` buttons.
6. **Command Palette Safety Invariant:** `Cmd+K` strictly excludes all motion commands, control acquisition/release, stop reset, and E-STOP.

---

## 7. Responsive Breakpoints

| Viewport / Container Condition | Behavior |
|---|---|
| `1360 × 860` (default launch) | Full TopBar (wordmark, profile pill, 4 segmented presets, mode, owner, control actions, E-STOP), collapsed `44px` ActivityBar, generous Dockview workspace. |
| `≤ 1180px` | Hide `Lite3 Studio` wordmark in TopBar (retain brand mark icon) to preserve horizontal breathing room. |
| `≤ 1060px` | Condense the 4 segmented workspace preset buttons into a single `Preset ▾` dropdown showing the active preset name. |
| `≤ 960px` | Hide inline Owner text chip (detail remains available in tooltip). |
| `860 × 560` (minimum window) | Zero horizontal clipping; right-side control action and anchored `E-STOP` remain fully visible and unshifted. |
| `≤ 680px` | Home 2-column launcher collapses cleanly to a single vertical column. |
| `≤ 660px` (detached popout) | Detached header compacts profile label and icon while keeping E-STOP anchored. |
| `max-height: 650px` | Sidebar vertical spacing tightens (`28px` rows, `1px` gap) so utility icons remain accessible. |
| `@container (max-width: 310px)` | Dockview panels reduce padding to `9px`, collapse `.grid3` to 2 columns, and step tables to `11px`. |

---

## 8. Do's & Don'ts

### Do
- Use canonical OKLCH tokens (`--bg-panel`, `--text-secondary`, `--focus`, `--ok`, `--lease`, `--warn`, `--danger`) inside `@layer` blocks.
- Keep `tabular-nums` on every live numeric readout, velocity, joint angle, FPS/latency counter, and timecode.
- Keep chrome achromatic: primary actions use Swiss monochrome (`--primary-bg` / `--primary-fg`), leaving color solely for signal.
- Keep live camera viewports on the always-dark optical stage (`--stage-bg`) in both themes.
- Ensure every non-confirmation overlay keeps `TopBar` and `E-STOP` visible and clickable.

### Don't
- Don't overload Signal Cobalt (`--focus`) onto healthy telemetry (`--ok`), control lease (`--lease`), or warnings (`--warn`).
- Don't add decorative gradients, glassmorphism, neon glows, or drop shadows to cards inside Dockview panels.
- Don't introduce CSS frameworks, bundled custom webfonts, or custom frameless OS titlebars.
- Don't add robot motion, lease transfer, stop reset, or E-STOP triggers to `Cmd+K`.
- Don't alter Tauri Rust commands, Python worker RPCs, SDK contracts, or `localStorage` persistence schemas when styling the UI.
