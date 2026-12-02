# UI redesign plan (draft, 2026-12-02)

Status: **P0–P5 implemented (2026-12-02), one commit per phase on `dev`.** Scope was `dashboard/` plus one additive endpoint
(`MKT-01`, the index strip — the owner chose Dhan as the source). No migrations.

Owner decisions: index strip from Dhan (new `MKT-01`); Monitor cockpit is always the landing page; P&L = realized + unrealized,
paper and live separate (no since-open "day P&L"); dark theme only; no drag/resize widgets; F-keys kept as aliases.
Deviations from the draft below: Fleet cards are unchanged (the cockpit table carries P&L instead); the right rail has no
"alerts" feed beyond risk events and the needs-attention list; the density toggle lives in the SYS popover.

**Follow-up (2026-12-02): hierarchical grid.** In-screen tabs were replaced by a nestable 12-column grid (`HGrid`/`HCell`) on Settings,
the deployment detail, Account, Data integrity, and every other screen was re-laid out in it (Cockpit, Fleet, Blotter & Risk, Broker, System,
Logs, Strategies, Instruments, Market data, Backtest, Research). Numbered screens, F-keys and `?ws=` links are unchanged.

## 1. Where we are

The UI is already a Bloomberg-style terminal: dark theme, 0px radii, tabular mono numerics, F1–F12 workspaces, a ⌘K
palette, a kill modal, a status footer and a mobile tab bar. The problem is **information architecture and
trading-awareness**, not the visual style.

| # | Gap (from reading `App.tsx`, `TopBar.tsx`, `SideRail.tsx`, `FleetView.tsx`) | Trader impact |
|---|---|---|
| G1 | The top bar shows **system** telemetry (DB OK, OUTBOX, WRK, LIVE ENABLED). It has no day P&L, open exposure or risk headroom. | "Am I OK?" needs 2–3 screens. |
| G2 | F1 Fleet cards show state, heartbeat and capital but **no P&L, positions or today's trades**. These are one click away in the detail tabs. | Monitoring is slow. |
| G3 | 12 flat workspaces. Monitoring is split across F1, F5, F9 and F11. | Tab-hopping during market hours. |
| G4 | There is no overview page. F1 is the landing page and is only a deployment list. | No cockpit. |
| G5 | Views style themselves with large amounts of inline `style={{…}}`. KPI tiles, panels and toolbars are re-implemented per view. | Inconsistent density, hard to restyle. |
| G6 | No shared pattern for a per-screen toolbar or sub-tabs. | Each screen invents its own. |
| G7 | The footer lists F1..F12 in one long string. The status text mixes toasts, jobs and WS state. | Noise. |

## 2. Reference: Fincept Terminal (inspiration only)

Fincept is a C++/Qt desktop app and **AGPL-3.0**. **We copy no code, assets or text.** We borrow layout ideas only and
re-implement them in React with our own tokens. Its screenshots show these patterns:

| Pattern seen in Fincept | Adopt? | Our version |
|---|---|---|
| Category tabs across the top, with a sub-toolbar of numbered sub-tabs (`1 BUILDER 2 STRATEGIES …`) | **Yes** | P3: 12 workspaces regrouped into 4 modes; each mode has a numbered sub-tab toolbar. |
| Scrolling ticker tape | **Yes, small** | P1: a thin strip of NIFTY, BANKNIFTY, VIX and open-position LTPs. Only if the data is already available (see §5). |
| Widget grid with a panel header (title, refresh, close) | **Partly** | P2: a fixed Monitor grid. No drag-and-drop or customizable layouts in v1. |
| Right "pulse" rail (breadth, top movers, market hours) | **Partly** | P2: a right rail with risk headroom, alerts and market hours (IST sessions). No global markets. |
| KPI tile row with sparklines, colored left border | **Yes** | P0: one shared `<Kpi>` component. Backtest and Fleet already use KPI tiles. |
| Equity vs buy & hold plus underwater (drawdown) chart | Already have equity + drawdown in F4 | Re-skin only (P5). |
| Bottom status bar: data source, latency, memory, session, API state | **Yes** | P1: a footer with data age, WS state, API latency and session phase. |
| Order ticket and quote panel | **No** | We deploy strategies and don't discretionary-trade. Rule 4 also forbids an order path outside `execution/risk.py`. |
| Enterprise upsell bars, AI chat, crypto/geopolitics/news screens | **No** | Out of scope. |

## 3. Design principles

1. Density over decoration. Keep the terminal look, tabular numerals, hairline borders and 0px radii.
2. **Always-visible safety state** on every screen: kill switch, live-mode indicator, broker connection, stream health.
3. Colour is semantic only: green/red for P&L sign, amber for warnings and stale data, red border for LIVE.
4. Every list keeps its age indicator and error card. Typed confirmations are untouched.
5. Keyboard first: F-keys, ⌘K, and 1..n for sub-tabs. Mouse is optional.
6. Migrate in thin slices, so every commit leaves the app working. No big-bang rewrite.

## 4. Phases

Each phase follows the repo rules: one milestone at a time, failing test first, `make verify-all` green before merge, and
`docs/guides/dashboard.md` updated in the same change.

### P0 — Primitives and tokens (no visible change)
- Add `components/ui/`: `Panel`, `Kpi`, `KpiStrip`, `Badge`, `Toolbar`, `SubTabs`, `Stat` (signed, tabular, Decimal-safe) and `Gauge`.
- Move the repeated inline styles from the 3–4 largest views into classes.
- Tokens: add `--pos`/`--neg` text-safe variants, spacing and density (`compact | comfortable`) as a CSS variable switch.
- Tests: Vitest for `Stat` (sign, colour class, no float rounding of money strings) and `SubTabs` keyboard handling.
- **Exit:** the existing Playwright smoke and flows pass unchanged.

### P1 — Persistent chrome (answers G1 and G7)
- **Top bar → trading strip:** P&L = realized + unrealized (paper and live separately; not a since-open "day P&L"), open exposure ₹, risk headroom (worst of daily loss,
  positions, orders), kill-switch state, broker state, and IST clock with session phase. System details (DB, outbox,
  workers) move into a popover and into F10.
- **Footer:** data age, RT state, API latency and a single status line. The F-key list goes into a ⌘K / `?` help overlay.
- **Live banner:** if any deployment is live, a thin red bar shows on every screen.
- Data: reuse `riskLimits`, `deployments` and the RT-01 stream. If day P&L needs a new field, it gets its own task and an
  API-reference entry, and is **not** computed from floats in the UI.
- Tests: Vitest with mocked queries for each strip state (kill engaged, stale stream, no creds). Playwright: strip visible on all workspaces.

### P2 — Monitor cockpit (answers G2 and G4)
- New landing workspace: **Monitor**. Grid: deployments table (state, heartbeat, day P&L, positions, last order),
  open positions, working orders, recent fills and risk events, plus the right rail (headroom gauges, alerts, market hours).
- Fleet cards are kept for create, start and stop. The cockpit links to the existing detail drawer.
- Tests: Playwright flow "create paper deployment → appears on Monitor with state and P&L → row opens its Fleet detail" (the cockpit is read-only by design, so there is no flatten there).

### P3 — Navigation regroup (answers G3 and G6)
Four top-level modes with numbered sub-tabs. F-keys stay as aliases, so no muscle memory is broken.

| Mode | Sub-tabs (current F-key) |
|---|---|
| MONITOR | 1 Cockpit (new) · 2 Fleet (F1) · 3 Blotter & Risk (F5) · 4 Account (F11) · 5 Broker (F9) |
| BUILD | 1 Strategies (F2) · 2 Backtest (F4) · 3 Research (F12) |
| DATA | 1 Instruments (F3) · 2 Market data (F6) |
| SYSTEM | 1 Logs & alerts (F7) · 2 System (F10) · 3 Settings (F8) |

- URL state keeps working (`useUrlState`); the workspace itself is now in the URL (`?ws=`), so shared links and reloads reopen the same screen.
- Tests: Playwright asserts every old F-key lands on the same screen as before.

### P4 — BUILD flow
- A strategy → backtest → research → promotion-gate stepper. It shows which gates are done (`n/20` paper sessions, review).
- "Use in backtest" and "deploy" keep their URL pre-fill. No new API.

### P5 — Polish
- Re-skin the F4/F12 charts to the shared palette. Empty, loading and error states are consistent everywhere.
- Accessibility pass (focus rings, contrast ≥ 4.5:1 for muted text, `aria-live` for the status line and kill state).
- A density toggle. A mobile review of the Monitor cockpit.

## 5. Decisions (resolved)

All five questions were answered by the owner (recorded in the status header above) and are implemented.

1. **Ticker tape / index strip:** yes, from the Dhan Data API through the new additive endpoint `MKT-01`. The strip shows an age indicator and goes stale-grey instead of showing old numbers as live.
2. **Day P&L source:** the owner defined P&L as **realized + unrealized, paper and live separate, with no since-open "day P&L"**. It is built from the existing per-deployment P&L stream (`useDeploymentStream`); the only additive API surface is `MKT-01`.
3. **Customizable widgets (drag/resize):** no. The Monitor grid is fixed.
4. **Landing page:** the Monitor cockpit, always (a plain `/` lands there; `?ws=` deep links still open other screens).
5. **Light theme:** no, dark only.

## 6. Risks

- Regrouping navigation can break `dashboard/e2e/` selectors, so P3 updates the tests in the same commit.
- P1 adds polling on every screen. It must reuse existing query keys (`depKeys.*`) so the cost is shared, not duplicated.
- Scope creep into discretionary trading (order ticket, charts). It stays out, per Rule 4.
