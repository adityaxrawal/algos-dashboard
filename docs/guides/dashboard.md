# Dashboard guide

As built (2026-12-01). Every page lists purpose, behaviour, states and the API ids it uses
([API reference](../api/reference.md)). Real-browser coverage: `frontend/e2e/` (Playwright).

**Conventions.** Times display in IST (API is UTC). Money is a decimal string. Server state is TanStack Query; the
Zustand store holds UI state only (workspace, toast, kill modal, stream status). Filters live in the URL
(`useUrlState`) so views are shareable. One RT-01 socket (`/api/v1/ws/stream`) feeds the query caches; a snapshot sets a
watermark and a delta applies only if `seq` is beyond it (reconnect → resume from the last seq). Every list shows its
age; every failed query shows an error card with retry; every mutation surfaces `error.code` + `request_id`.
Dangerous actions use a typed confirmation (`TypedConfirm`): the button stays disabled until the exact phrase is typed.

**UI primitives** (`frontend/src/components/ui/`): `Panel`, `Kpi`/`KpiStrip`, `Badge`, `Stat`, `Gauge`, `Toolbar`, `SubTabs`, `HGrid`/`HCell`. New
screens use these instead of ad-hoc markup. `Stat` and `utils/decimal.ts` format and sum money from decimal strings (BigInt, never
float). Colour is semantic only: green/red = sign of a number, amber = warning/stale, red panel border = live. Density
(`<html data-density="compact">`) is a CSS-variable switch. Static inline styles are generated utility classes (`utilities.css`, `u-*`, `!important` so the cascade matches the old inline styles); only runtime-computed styles stay inline.

**Layout: hierarchical grid, not in-screen tabs.** A screen is one 12-column `HGrid`; each `HCell` (span 3–12) holds a panel, a stack of
panels or a nested `HGrid`. Everything that used to hide behind a tab (Settings' six tabs, the deployment detail's six tabs, Account's four broker
blocks, Data integrity's three tabs) is a panel on screen at once. Below 1100px the grid is one column; `hg-first-sm` hoists a cell to the top
there (the cockpit's "Needs attention"). The only tab-like navigation left is the four modes with numbered screens (F-keys, digits, `?ws=`).

**Persistent chrome** (every screen): a red **LIVE TRADING ACTIVE** bar while any live deployment is active, a red **KILL SWITCH
ENGAGED** bar while the kill switch is on, the **trading strip** (paper P&L, live P&L, exposure at cost, worst risk-headroom gauge,
kill state, broker, IST clock + session; system details sit in the SYS popover), and the **index strip** (NIFTY / BANKNIFTY /
INDIA VIX from `MKT-01`; hidden without broker credentials, marked STALE if the feed fails). The P&L cells are **today's** P&L
(IST trading day: realized today + current unrealized, summed per mode from decimal strings across deployments in a streamed state:
preflight, running, paused, pausing, stopping, errored); the lifetime figure (since each deployment started) sits in the tooltip and
in the Monitor subtitle. The footer shows real-time frame age (amber > 20 s, red > 45 s), API latency (median of the last 20
calls), session phase and the status line. `?` opens the keyboard help.

**Navigation.** Four modes, each with numbered screens (`frontend/src/nav.ts` is the single model; a unit test asserts every
workspace sits in exactly one mode):

| Mode | Screens (digit · F-key) |
|---|---|
| MONITOR | 1 Cockpit (`` ` ``) · 2 Fleet (F1) · 3 Blotter & risk (F5) · 4 Account (F11) · 5 Broker (F9) |
| BUILD | 1 Strategies (F2) · 2 Backtest lab (F4) · 3 Research (F12) · 4 Library (F13) |
| DATA | 1 Instruments (F3) · 2 Market data (F6) |
| SYSTEM | 1 Logs & alerts (F7) · 2 System health (F10) · 3 Settings (F8) |

Clicking a mode opens its first screen; digits 1..n switch screen inside the current mode (ignored while typing in a form
control); every F-key and the backtick still open the same screen as before and switch the mode with it. ⌘K / `/` is the command
palette, `?` the key help. The browser tab title follows the screen, and the URL carries `?ws=<workspace>` (omitted for the Monitor
landing page) so a shared link or a reload reopens the same screen with its other filters (`?lib=`, `?status=` …) intact. The old left rail and mobile bottom bar are gone; the mode
and screen tabs scroll on narrow screens.

**Accessibility & polish.** Every text colour token meets WCAG AA (4.5:1) on every surface — enforced by a unit test that reads
the real `styles.css` tokens (and a second test pins the chart palette to the same tokens). One visible focus ring for
buttons, inputs, tabs and clickable rows; clickable Monitor rows are keyboard-activatable (Enter/Space); loading uses `role="status"`,
errors `role="alert"`, the footer status line is `aria-live`; animations stop under `prefers-reduced-motion`. **Density**
(comfortable / compact) is toggled in the SYS popover and persisted in `localStorage`. Loading and empty states are the shared
`Loading` / `Empty` components. On narrow screens the Monitor puts "Needs attention" above the tables.

| Key | Page | Main API |
|---|---|---|
| ` | Monitor cockpit (landing page) | DEP-01/10, ORD-01, RSK-01/05, BRK reconciliation, MKT-01 |
| F1 | Deployments (paper + live) | DEP-01..12, RT-01 |
| F2 | Strategy library, presets, promotion gate | STR-01..09 |
| F3 | Instruments & watchlists | INS-01..08 |
| F4 | Backtest lab | BT-01..10, STR-03/04, SET-01 |
| F5 | Blotter & risk | ORD-01..04, RSK-01..05 |
| F6 | Market data (tabs: HEALTH · COMMANDS · EXPLORE · INTEGRITY) | MD-01..06, DHL-01..04, SYN-01..09, CMD-01..07 |
| F7 | Logs & alert history | SYS, ALR-01 |
| F8 | Settings (one grid: Defaults · Calendar · Alerts · Cost model · F&O · Advanced) | SET-01..08 |
| F9 | Broker connection + live reconciliation | BRK-01..04, REC-01..03 |
| F10 | System health, jobs, stream | SYS-01..07, RT-01 |
| F11 | Account (funds, holdings, positions, orders, trades) | ACC-01..06 |
| F12 | Research: optimiser, walk-forward, overfitting statistics | RES-01..04, STR-03 |
| F13 | Library: every strategy plugin, its prereg, data coverage and §6.2 gate batches | LIB-01..08 |

## Monitor (`` ` `` key, landing page)
The "am I OK right now?" screen. Read-only: every action deep-links to Fleet, Blotter or Broker. Layout: a KPI strip (paper P&L today, live
P&L today, combined, each with the since-start figure in its subtitle; exposure at cost, running, orders today — an exact count, not the first page); **Deployments** (live first, P&L, positions, capital, heartbeat — a row
click opens that deployment's Fleet detail); **Open positions** across active deployments (biggest exposure first, exact
decimal exposure); **Working orders** and **Recent fills** (today); and a right rail: **Needs attention** (kill switch, errored deployments,
recently failed starts (24 h), deployments paused with an error such as an expired broker token (critical for live), stale heartbeats,
deployments **halved by the edge-decay monitor** (M23.1; critical for live) or **stopped by it** (critical, 24 h),
broker reconciliation mismatch/stale, missing credentials; critical first), **Risk headroom** gauges,
**Market hours** (NSE equity / F&O, IST, from the server calendar: holidays show "Market closed — <name>", a Muhurat session shows its own window; if the calendar call fails the weekday rules are used and the panel says "Calendar unavailable") and recent risk events. A missing
P&L shows `—`, never a made-up 0. "Orders today" is the IST trading day (the UTC date would still show yesterday until 05:30 IST).

## F1 Deployments
Create (mode paper/live, strategy + params from the STR-03 schema, preset loader, instruments, capital pre-filled from
SET-02, per-deployment risk limits, session overrides `entry_start/entry_end/square_off`), then cards with state badge,
heartbeat age (amber when stale), start / pause / resume / stop. The detail is a grid of panels (no tabs): P&L chart, overview with pre-flight, positions (flatten with typed
symbol), orders (fill price, **slippage**, per-charge costs, cancel), drift, logs.
- **Live** cards have a red border and a `LIVE` badge; **GO LIVE** opens the pre-flight (every check with a remediation
  hint). All green → type `<strategy> LIVE` → one-time token (60 s countdown) → start. The dialog states capital,
  params, the global max daily loss and the minimum-size caps.
- **Stop** asks: stop & hold positions, or stop & square off.
- **Reasons (M23.3):** pause, resume, stop and **SIZE ×f** each open a dialog that needs a written reason (≥ 5 characters); it is
  stored in the deployment's log and the audit log. SIZE sets the factor (×1, ×0.75, ×0.5, ×0.25) that scales **new entries** only — exits are
  never cut; an amber `SIZE ×0.5` badge shows a reduced deployment (the edge-decay monitor halves it the same way).
- **Edge badge (M23.1):** a tested deployment shows `EDGE n/10` (warming), `EDGE IN BAND` / `EDGE ABOVE` / `EDGE BELOW` (hover:
  cumulative return vs the gate OOS band's 5th–95th percentile) or `NO BAND` (no stored §6.2 out-of-sample returns for its config).
- A reconciliation banner appears when live deployments exist and broker/local differ or the check is stale.
- States: empty ("no deployments yet"), kill-switch banner (start/resume blocked), `errored` with its reason.

## F2 Strategy library
Registered plugins (STR-01); selecting one shows the parameter form, **presets** (save as, update, rename, delete,
load), "use in backtest" / "deploy" (pre-fills F4/F1 via the URL), and the **promotion gate**: qualifying paper
sessions `n/20`, latest review, approve (disabled until 20 sessions) / reject with reviewer + notes. Badge `LIVE ALLOWED`
only when sessions ≥ 20 and the latest review is an approval.

**Pipeline** panel (top of the selected strategy): BACKTEST → RESEARCH (recommended, never gates) → PAPER (`n/20` qualifying
sessions) → REVIEW → LIVE, each with state (done / next / todo / blocked / loading), a GO button to the screen where the work
happens (strategy and preset pre-filled via the URL), and a one-line "NEXT" hint. It only presents what the API already serves
(completed backtest runs, research history, promotion status); the live gate itself is the server's `promotion.passed` and is never
recomputed in the UI. A rejected review shows as blocked; a missing/loading answer shows `…`, never a false "done".

**New strategy** panel (below the library): pick an id and a template and it shows the exact `algod new-strategy` command plus every file
it would generate. The web app never writes code; run the command in a terminal (STR-10).

## F3 Instruments & watchlists
Instrument master search/sync, instrument detail, watchlist CRUD (409 on duplicate names).

## F4 Backtest lab
Setup form from the supported request fields (symbols NSE equity, timeframe, dates, OOS split date, capital, slippage,
overnight / intraday square-off, six risk limits) + strategy params from the schema + presets; defaults come from F8.
Queue panel (jobs, cancel); run history with open / **clone** (loads the config into the form) / delete / compare
(2–6); results: metric tiles, hashes, CSV exports, equity + drawdown, **IS vs OOS** (by exit date), year/month/weekday
breakdowns, trades. Position sizing (mode + value + cap) is chosen here and in F1 create. The fill model (price, latency, spread, vol-scaled slippage, participation cap) is set here. Stops/targets/trailing are strategy-managed (`strategies/toolkit.py`). The setup form also carries the F&O block (see *F&O backtesting*
below). Walk-forward and the optimiser are not on this screen: they live in **F12 Research**, over the same setup.
Cloning a run restores its parameters as soon as that strategy's schema is available (no timer): they are never replaced by defaults.

## Research discipline in F4 and F12
`docs/research/prereg/registry.json` binds a strategy to its pre-registration and hold-out start (see `docs/research/prereg/README.md`). For such a strategy:
- The **TO** date picker stops the day before the hold-out, and a run that reaches it is refused (`HOLDOUT_LOCKED`, 409; the reason names the lock date and the prereg) until the prereg has a recorded §6.2 pass. A prereg that failed §6.2, or whose one final run is taken, stays locked for good. After a pass the UI may read the hold-out; each read is logged in the ledger as `ui-holdout-read`.
- A line above RUN shows what the run will do: `Pre-registered as <prereg>: N new trials will be counted (M already recorded)`. Every accepted run (backtest, optimise, walk-forward) appends one `docs/research/ledger.md` row per **distinct** configuration (`run=ui`, same hash as the CLI), so dashboard runs count toward the Deflated Sharpe; a repeat adds none. The ledger is a tracked file: commit the rows like the CLI's.
- A strategy with no prereg is never blocked; a run that reaches the default hold-out start is flagged in its warnings.

## F5 Blotter & risk
- **Kill switch**: reason (required), engage (typed `KILL`; optional layer 2 broker cancel/close-all and layer 3 Dhan
  account switch), release (typed `RELEASE`; with live exposure also needs a clean reconciliation).
- **Headroom gauges**: daily loss, open positions, orders today vs the global limits (amber above 80 %). **Daily loss** is the
  server's figure (`GET /risk/daily`): the *worst single deployment's* loss today (realized today + unrealized, IST day), because the
  engine enforces `max_daily_loss` inside each deployment; a winning deployment never offsets another's loss. Orders today is an
  exact server count (rejected orders excluded).
- **Global limits** (max daily loss, open positions, orders/day, position value). Removing the daily loss limit needs a
  typed `REMOVE` (live cannot start without it). Limits apply at each deployment's next start.
- **Risk events** (kill switch, limit breach, risk reject) with CSV export.
- **Blotter**: unified paper+live orders; filters mode/status/symbol/date range (≤ 1 year) in the URL; CSV export; row →
  drawer with the state timeline, fills (costs, slippage) and cancel for working orders.

## F6 Market data
Four tabs (M33.5); the tab is in the URL (`?f6=commands`), so a link or a reload opens the same tab, and the top-bar
DATA and SYNC chips open HEALTH:
- **HEALTH** — data health, the data sync and live capture, and the system strip (sections below).
- **COMMANDS** — run any data command or `make data-*` recipe (section "F6 commands" below).
- **EXPLORE** — coverage matrix, ingest jobs (deduplicated; the default window is the last 30 IST days), candles, gaps,
  quality findings.
- **INTEGRITY** — corporate actions, universes, liquidity scan and the NIFTY 500 history.

## F7 Logs & alert history
Live worker telemetry stream and the durable alert outbox (status/severity filters, attempts, last SMTP error).

**Report** panel: daily or weekly (7 UTC days) per-deployment trades, net P&L, costs, win rate, average slippage vs the reference price,
kill-switch events and error-log lines; then **SLEEVES** (P&L per sleeve and mode, live sleeves and the account with their drawdown
against the M21 stop) and **STRATEGY BANDS** (each tested deployment against its edge-decay band, size factor) — M23.2. **EMAIL** queues the same report as an HTML + plain-text message through the SMTP outbox
(once per period/day while pending; delivery follows the outbox worker). CLI: `algod report --period weekly [--send --flush]` (RPT-01/02).

## F8 Settings
Defaults (timezone display IST, capital, slippage, session rules) · Cost model (per segment, effective vs default,
reset, indicative cost of a ₹10L round trip; verification status is in `backtest/costs.py`) · Calendar (NSE holidays) ·
Alerts (event toggles, recipients ≤ 10, daily summary time, SMTP status, test send; disabling kill-switch alerts needs a
typed `DISABLE`) · Advanced (audit log, contract-note reconciliation). Secrets are never shown or returned.

**Event calendar** (Settings, under the NSE holidays): the dates event-aware strategies skip (Union Budget, RBI policy, FOMC, election results, other), with a source link. Edit rows in the table, ADD EVENT, or paste CSV (`date,label` or `date,type,label,source`) and IMPORT (rows are added to the table, nothing is written until SAVE CALENDAR). A bad row blocks saving and says which field. Saving writes `config/events.csv` directly and leaves an audit entry. No strategy reads it yet; the planned F&O credit-spread gate (M22) will.

**F&O verification checks** (Settings → F&O, top): the latest saved result of `fo-reference-check` and `fno-expiry-check` (PASS / PASS WITH NOTES / FAIL / PARTIAL / NOT RUN, what differs and example dates) and the last measured option bid-ask spread by strike distance with its date (amber after 30 days). Read-only: they are CLI runs (`make data-fno`; `algod option-spreads` only works in market hours).

## F9 Broker
Token status/expiry, renewal, write-only credentials, static-IP whitelist check, ops pre-flight, and the **live
reconciliation** panel (state, diff table, "reconcile now", acknowledge with name + reason; unknown working broker
orders must be cancelled, not acknowledged).

## F10 System
Health strip, background jobs (cancel), RT-01 status and `system` alerts, workers (deployments), log tail.

## F11 Account
Funds, holdings, positions, orders, trades from the cache with per-block `synced_at`, a refresh/sync button, and the
red reconciliation banner on mismatch.

## Top bar & modals
Paper running count, Dhan connection, DB status, `RT LIVE/OFF`, `KILL ON` when the switch is engaged. **KILL ALL**
engages the global kill switch (layer 1); layers 2/3 are in the same modal with their own confirmations.
Command palette: `⌘K` (FLEET, STRATEGY, BT, BLOTTER, DATA, LOGS, SETTINGS, BROKER, SYSTEM, ACCOUNT, KILL ALL).

## F&O backtesting (F4 / F12 form block, F8 → F&O panels)
**VERIFY AGAINST DHAN** (F8, F&O panels, FNO-08): compares lot sizes and expiry weekdays with the cached Dhan NSE_FNO master (sync instruments in F3 first). The master
describes current contracts only, so it writes verified rows effective **today** and leaves earlier history UNVERIFIED; changed values and thin evidence are listed, not guessed.

- **Form:** tick *Trade F&O*, add underlyings with their Dhan security id (indices are cash-settled; stocks are treated as physically settled and closed
  before expiry), choose options and/or futures (a run is **one or the other**: expired options are intraday at the chosen interval, which must equal the
  timeframe; expired futures are **daily only**), weekly/monthly expiry, strikes either side of ATM, calls/puts, whether shorts are allowed, and optional margin
  overrides. Equity symbols may be left empty.
- **Strategies** read the chain through `ctx.contracts` (`spot`, `chain`, `atm`, `nearest_expiry`) and trade the returned contract symbols. Results show
  **warnings**: unhedged short options (undefined risk), unverified lot sizes, days/strikes Dhan had no data for, stock positions closed before expiry.
- **F8's F&O panels** hold the editable margin approximation, the **lot-size history** and the **expiry rules**, each row marked verified/unverified, with an
  expiry-date preview to compare against NSE's calendar. The seeds are unverified — fill them in before trusting F&O results.
- **Live:** orders that open or grow F&O exposure are checked against Dhan's margin calculator first (risk-reducing orders are never blocked; if the calculator
  is unreachable the entry is refused).

## F6 data health (MIS-1, MIS-5, PAR-8)
The top of F6 answers "is yesterday's data in?" without a terminal:
- **Datasets** — one row per dataset (Dhan daily and 5-minute bars, the NSE archives, press releases, F&O minute cache): last date stored, the last trading day that *should* be stored (from the NSE calendar and each file's publication time), and the lag in **trading days** (a holiday is not lag). Green = current, amber = 1 day behind, red = 2+ days behind or an error in the ingest log, "no data" = nothing stored. The Dhan bar stores use the date half of the symbols have reached, so a fetch that only refreshed a few symbols still reads stale; "N behind" counts the rest. Datasets the nightly job does not refresh are marked and never turn the top bar amber.
- **COVERAGE** (NSE datasets) — the last 60 days as a calendar: stored, closed, not published (404), fetch error, or ▲ a trading day that was never fetched; plus duplicate keys and per-row quality flags from `nse-report`.
- **Nightly job** — last run (per-step result, log tail), next run, and whether the LaunchAgent is installed. **Dhan token** — validity and time left (the Dhan fetch fails once it expires). **OPEN <report>** shows the latest `make data-check` report.
- The top bar's **DATA** badge is amber when any monitored dataset is stale or the nightly run failed (red is reserved for trading risk) and opens this screen.
- Email: one message per stale dataset (or failed nightly run) per day through the alert outbox (Settings → Alerts → "Stale or failed data"); sent after each nightly run and by `algod eod-report`.
- **Shortcuts (M33.7)** — a red or amber dataset has **FIX**, which opens COMMANDS with its refresh command filled in
  (you still press RUN); the nightly card has **RUN NOW** (refused while a nightly runs) and **RERUN** per step.

## F6 commands (M33, CMD-01..07)
Every data command, runnable without a terminal ([data commands §9](../operations/data-commands.md) has the details):
- **Recipes** across the top: the `make data-*` targets, each a list of steps run in order as one job.
- **Left** — the commands by group (Dhan · NSE & universes · F&O · Checks · Backup & jobs) with source, typical
  duration, AUTO (runs by itself; hover for when), RISKY, and the last run (from any origin: terminal, nightly or here).
- **Centre** — a form generated from the `algod` parser (help text, defaults as placeholders, ranges), the exact command
  line it will run, **DRY RUN** where the command has one, and for risky commands a box where you type the command's
  name. A line in amber says what the server will refuse and why (nightly running, the bulk-fetch lock holder, market
  closed, token missing or expired).
- **Right** — the run console: live log, elapsed time, the exit code and what it means, the run's counters
  (requests, written, skipped, failed, holes) and **CANCEL**.
- **Bottom** — run history with each run's `data_runs` counters, the selected command's ledger from every origin, and
  the last 7 days per command (DHL-04).
- Runs are detached: they keep going if the browser closes or the server restarts (the console re-attaches).

## F6 data sync and live capture (M32, SYN-01..09)
Under the health panel, **DATA SYNC** shows the background sync and the live capture (both off until switched on here):
- **State and controls** — the same text as the top-bar chip, budget used of the day's allotment, last EOD date and run;
  **RUN NOW** (catch up now), **PAUSE / RESUME**.
- **Per timeframe** — series in the catalog, last official bar, tasks done today, open and failed.
- **Rebases** — series whose history changed by a constant ratio (split/bonus/re-adjustment) and were refetched in full.
- **Failed tasks** — symbol, window, attempts and the error, each with **RETRY**.
- **Live** — feed state, instruments that ticked / subscribed, last finished minute, late ticks; **provisional days**
  (live bars not yet replaced by official ones, gaps, official fetch failures) and **agreement** (minutes in both, share
  of closes within one tick, volume ratio).
- **Settings** — **AUTO-SYNC** and **LIVE CAPTURE** switches (saved at once); rate, daily allotment, EOD-ready time, live
  universe, timeframes and backfills per day (SAVE / DISCARD); the probe-dependent settings are folded away.
- The top bar's **SYNC** chip (`SYNC 1,204/3,812 · LIVE 509/510 · 10:42`) opens this screen; a refused Dhan token also shows
  a red banner on every screen. On 1-minute candles, today's provisional minutes are drawn hollow amber.

## F6 data integrity (MD-07..10, UNI-01..05)
The **INTEGRITY** tab has a **Data integrity** grid (corporate actions, universes and liquidity scan side by side):
- **Corporate actions** — Dhan prices are split/bonus-adjusted but DAILY volume is raw, so record each event (factor = new
  shares per old: 10:1 split → 10, 1:1 bonus → 2). Backtests and research re-base daily volume from them (opt out with the
  "re-base daily volume" box in F4/F12). *Check a symbol* looks for persistent steps in raw daily volume and offers **USE** to
  prefill the form — a step can also be genuine news, so confirm before recording.
- **Universes** — paste/replace a point-in-time index CSV (`symbol,valid_from,valid_to`). Pick it in F4/F12 and the backtest can
  A universe **generated** by `algod constituents-build` (or locked with `algod universe-lock <name>`) shows a LOCKED badge and its version (first 8 hex of the content hash): the dashboard cannot replace or delete it (`UNIVERSE_READ_ONLY`, 409) and its name cannot be saved over; rebuild it with the CLI. Pasted universes stay editable.
  only trade a symbol inside its membership window (survivorship control).
- **Liquidity scan** — which candidates pass a minimum turnover/price on a date, and why the others do not. F4/F12 apply the
  same floors per run; eligibility refreshes weekly from data before that week, so there is no lookahead and no flicker.

## F4 analytics (BT-12) and F1 drift (DEP-13)
Every finished backtest in F4 shows an **Analytics** panel: rolling Sharpe/volatility (window selectable), benchmark-relative
stats when a BENCHMARK symbol is set (beta, alpha, correlation, tracking error, information ratio, up/down capture), regime
attribution (bull/bear and high/low-vol days, read from the benchmark or the first traded symbol), a **cost waterfall**
(ideal P&L → slippage → each charge → net) and **MAE/MFE** with the P90 adverse excursion of winners (a stop tighter than that
would have cut 90 % of them). Runs made before M10 lack reference prices, so their slippage reads "unknown" until re-run.

The F1 deployment detail has a **DRIFT** panel: pick a finished backtest of the same strategy and it compares the deployment's
own trading days with the backtest's trades in that window — slippage bps, charges per trade, trade count (missed signals),
win rate, expectancy. Fewer than 5 trades is reported as "not enough to judge", never as a verdict.

## F12 Research pipeline (MIS-2)
The top of F12 is the owner's read-only view of the research files: a **hold-out banner** (lock date, each bound strategy and whether its hold-out is locked, unlocked after a §6.2 pass, closed for good, or used), one **card per prereg** (stages approved → signal test → register, or approved → §6.2 gate → hold-out; the §6.2 checks as value vs bar with pass/fail; ledger trial count; buttons for the prereg, each linked report and the ledger), and the **accepted-signal register**. Documents open in a viewer rendered server-side (escaped; no raw HTML). Approvals stay commits you make: there is no approve button. The optimiser and walk-forward below it are the EXPLORE half; their runs count as trials (see "Research discipline").

## F13 Library (M30)
One row per strategy plugin, sorted by funnel stage then name (**never by a performance number**): promotable → gate
passed → approved (ready to gate) → gate failed → hold-out spent → draft → plugin missing. A multi-underlying F&O
prereg gets one sub-row per underlying (each is its own gate run). Columns: sleeve, instrument, state badge (DRAFT,
APPROVED, GATED, PAPER n/20, PROMOTABLE, HOLD-OUT), the prereg's trial count, **coverage** (option strategies: the
lowest grid-point option-leg coverage of the strategy's probes in the latest `fno-coverage-<UL>-*.json`; equity and
futures-only: symbols with bars), the **verdict** (PASS / FAIL / NOT TESTABLE YET / NOT RUN, or the run's state) and
the §6.2 check values (hover for the threshold). The header shows the trials across the library (each prereg once).
- **Run selected:** tick approved rows (a row without a loadable prereg of the plugin's version, or already gated, is
  disabled and says why) → the estimate (engine runs, time once the strategy has a timing, data gaps that would refuse a
  run) → START BATCH. The request carries an Idempotency-Key, so a double click never starts two batches.
- **Batch panel:** each run's state, runs finished, time left, CANCEL (stops between grid points; finished runs stay)
  and RESUME. It moves with the job's WebSocket frames and polls every 3 s as a fallback. Pick older batches from the list.
- **Gate run detail** (click a verdict): the checks with thresholds and notes, walk-forward folds, the grid as a Sharpe
  heatmap (◆ = selected; one slice per value of a third parameter), stitched OOS equity and drawdown, gross vs costs vs
  net, the selected parameters' trades (first 500), warnings (coverage, survivorship, margin sample), the prereg text,
  its ledger rows and the report. **OPEN IN F4** loads the selected parameters into the Backtest lab as a normal run —
  it counts as a trial of the prereg. Runs gated from the CLI (`algod strategy-test --prereg`) appear like batch runs;
  verdicts from before M30 are added once with `algod library import-reports` (no equity, trades or warnings).
- **Hold-out run (§6.3, M31.2):** the HOLD-OUT column offers **RUN HOLD-OUT** only on a line that passed §6.2 and has
  not had its run (hover the dash for why not). After a confirmation it runs the gate's selected parameters once over
  the locked window (earlier bars only warm the strategy up); pass = Sharpe > 0 and drawdown within the §6.2 limit. It
  is refused before it starts while data is missing or does not reach the present. The result (ledger `final` row,
  report, a hold-out run in the batch panel) can never be redone; F4/F12 may read the hold-out window only after it.
  CLI: `algod library holdout <strategy> [--underlying X] --confirm`.
- **Paper from the gated config (M31.3):** once a line's hold-out passed, the PAPER column offers **CREATE PAPER**:
  a paper deployment (one per underlying, one open at a time) with the gate's selected parameters, the Settings sleeve
  capital, the spec's timeframe and instruments, marked GATED and TESTED in F1. It is created, not started: F1 opens so
  you can check the preflight and press START. Other parameters are a new prereg; F1 may still deploy by hand, but
  those sessions never count toward promotion. Every deployment now runs at its TIMEFRAME (daily, or N-minute bars).
- **Paper fills at the quote (M31.4):** with a Dhan feed, a paper order fills at the best ask (buy) or bid (sell) from
  Dhan's 5-level quote, walked for its size, so F1's slippage column shows a measured value; without depth (or on the
  simulated feed) the cost model prices it and the fill is not counted in the promotion slippage check.
- **Promotion review paper checks (M31.4):** for a strategy with a prereg, the PROMOTION GATE panel lists the newest
  gated paper deployment of each line: trades, measured fills, measured vs modelled slippage and their ratio, the
  baseline run and its drift flags. **RUN BASELINE** re-runs the gated config over the paper window (warmed up on
  earlier bars). APPROVE needs ≥ 5 trades and measured fills per line, a finished baseline that covers the paper
  window, slippage ≤ 1.5× the model and, for any 'bad' drift flag, a written explanation (stored with the review).

## F12 Research
Optimise or walk-forward a strategy over the same setup as F4 (symbols, dates, capital, slippage, sizing, fill model).
- **Parameters to search:** tick the numeric/enum/boolean parameters to vary (min/max/step or a value list); the rest keep
  the fixed values. A live counter shows the grid size and that a seeded sample of `max iterations` will run if it is larger.
- **Optimise:** results show the best parameters, **Deflated Sharpe** (is the winner still significant after N tries?),
  **PBO** (how often the in-sample winner loses out-of-sample), **plateau score** (broad peak vs lone spike), per-parameter
  sensitivity, the trial table, and — with a hold-out % — the winner scored on the unseen tail. A banner translates these into
  PASSES SCREEN / UNPROVEN / LIKELY OVERFIT. Statistics use returns in excess of the 6.5 % risk-free proxy, like the Sharpe objective.
- **Walk-forward:** per fold the strategy is optimised on the training window and run on the next unseen window; the page shows
  the stitched out-of-sample equity, OOS Sharpe/return, IS→OOS degradation, profitable folds and parameter stability.
- **Monte Carlo** (bootstrap, shuffle or block) is on every finished backtest in F4: percentiles of final return and max
  drawdown plus P(loss) and P(drawdown > 20 %).
- Same seed ⇒ same sample ⇒ identical results; artifacts carry config/code/data hashes (`data/research/<run_id>.json`).

