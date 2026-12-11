# Post-M33 Dashboard UI Audit Findings

- **Date:** 2026-12-12
- **Scope:** Whole dashboard UI (`frontend/src/`: persistent chrome, navigation, Monitor cockpit, F1–F13, prioritizing F6 Market Data and M30–M33 additions) checked against `docs/guides/dashboard.md`, `frontend/src/styles.css`, and `frontend/src/utilities.css`.
- **Method:** Static code audit of `frontend/src/` + live Playwright browser inspection at `1440×900` and `1000×800` against the real FastAPI + Vite server (`http://localhost:5173`).
- **Status:** **Findings doc only** — no UI code fixes applied yet (per owner decision 2026-12-11: findings doc first, fixes after approval).

| Severity | Count | Summary |
|---|---:|---|
| Critical | 2 | `HealthPanel` `OPEN <report>` squashed inside `.panel-head`; backtick shortcut hijacks inputs |
| Major | 22 | Clipped/overflowing tables (`F2`, `F6`, `F7`, `F13`), hidden `dry_run` prefill, raw UTC timestamps, float math on money, missing loading/error states, pagination reset by polling, undefined `u-*` classes |
| Minor | 13 | Duplicate `RUNNING` badge, stale/misleading badges, label/a11y gaps, timer fan-out, header clipping |
| Polish | 5 | Remaining static inline styles, non-persisted filter state, index keys, `window.confirm` mix |

---

## Critical

- [ ] **C1. `HealthPanel` `OPEN <report>` renders `<pre>` inside single-line `.panel-head`**
  - **Where:** `frontend/src/views/data/HealthPanel.tsx:152-162, 282-285` (`Panel.tsx:20-23`, `styles.css:266-283`)
  - **Issue:** `ReportViewer` returns a Fragment with the toggle button and `<pre data-testid="report-text">`, passed into `<Panel title="DATASETS" right={right}>`. `Panel` puts `right` directly inside `.panel-head` (`display: flex; align-items: center; white-space: nowrap; overflow: hidden`), so opening the `data-check` report renders the multi-line `<pre>` squashed inside the header bar and clipped.
  - **Fix:** Lift `reportOpen` into `DatasetsHealthPanel`, pass only the toggle button to `right`, and render `<pre data-testid="report-text">` inside the `<Panel>` body.

- [ ] **C2. Backtick (`` ` ``) global shortcut hijacks typing in inputs/textareas and `<select>` triggers `/` / `?`**
  - **Where:** `frontend/src/App.tsx:53-56, 91-98`
  - **Issue:** `handleGlobalShortcut` calls `keyToWorkspace(e.key)` without checking `isTypingElement()` or modifier keys (`e.metaKey || e.ctrlKey || e.altKey`), and `keyToWorkspace("\`")` returns `"MONITOR"`. Typing a backtick inside any input/textarea calls `e.preventDefault()` and jumps to Monitor. Additionally, `isTypingElement()` omits `SELECT` and `isContentEditable` (unlike `components/ui/subTabKeys.ts:18-22`), so `/` and `?` still fire while a `<select>` is focused.
  - **Fix:** Guard `keyToWorkspace` with `!isTypingTarget(e.target) && !e.metaKey && !e.ctrlKey && !e.altKey`, reusing `isTypingTarget` from `components/ui/subTabKeys.ts`.

---

## Major — F6 Market Data (M32 / M33)

- [ ] **M1. `DATASETS` table right action column (`COVERAGE` / `FIX`) is clipped off-screen at `1440×900`**
  - **Where:** `frontend/src/views/data/HealthPanel.tsx:87-95, 132-143, 287-299` (observed live in Playwright at `1440×900`)
  - **Issue:** Long `STORE` descriptions (e.g., `NSE holiday calendar`, `Event calendar`, `Dhan margin sheet`) stretch `.term-table` wider than `.table-wrap` at 1440px, pushing the right-most `COVERAGE` and `FIX` action buttons outside the visible panel unless the operator scrolls horizontally. Also, `COVERAGE` and `FIX` sit in `<td className="u-ws-nowrap">` with zero horizontal gap between buttons.
  - **Fix:** Give `RowStoreCell` / `DATASET` wrapping or `max-width` / `white-space: normal`, keep the action column sticky or compact (`u-d-flex u-gap-4px`), and ensure `FIX` is visible without horizontal scrolling at 1440px.

- [ ] **M2. `LAST 7 DAYS` table right columns (`LAST EXIT`, `MEAN`) are clipped at `1440×900`**
  - **Where:** `frontend/src/views/data/commands/RunHistory.tsx:66-102` (observed live in Playwright at `1440×900`)
  - **Issue:** In the 4-column right card (`LAST 7 DAYS`), `LAST EXIT` is cut off as `LAST EX` and `MEAN` is completely off the right edge inside `.table-wrap` because `COMMAND` + 6 numeric columns exceed the narrow card width.
  - **Fix:** Give `LAST 7 DAYS` a wider grid span or compact column headers (`FAIL`, `REQ`, `WRIT`, `EXIT`, `MEAN`) / `white-space: nowrap` sizing so all columns fit cleanly at 1440px.

- [ ] **M3. `dataFix` `fno_options` prefills `dry_run: true` into a hidden form field**
  - **Where:** `frontend/src/utils/dataFix.ts:18`, `frontend/src/views/data/commands/CommandForm.tsx:80, 110-115`, `frontend/src/utils/commandForm.ts:19-52`
  - **Issue:** `CommandForm` hides `dry_run` from rendered inputs (`a.name !== "dry_run"`) because a dedicated `DRY RUN` button exists, yet `initialValues` and `toFields` still include all `cmd.args`. When `FIX` on `fno_options` sets `dry_run: true`, `RUN` silently performs a dry run with no visible checkbox to turn it off.
  - **Fix:** Remove `dry_run` from `dataFix.ts` (let the user click `DRY RUN` or `RUN`) and strip `dry_run` in `initialValues`/`toFields` for `RUN`.

- [ ] **M4. `RunConsole` locks scroll to bottom on every 1s poll & refetches on historical open**
  - **Where:** `frontend/src/views/data/commands/RunConsole.tsx:31-38` (also observed on tall forms like `nse-fetch`: scrolling down to `RUN` pushes `RunConsole` output off the top of the viewport)
  - **Issue:** Setting `pre.current.scrollTop = pre.current.scrollHeight` on every `text` update prevents reading earlier log lines during a live run. Separately, the second `useEffect` invalidates `["v1", "data-commands"]` whenever `q.data?.status` is terminal—even when opening an already-completed historical run from `RunHistory`.
  - **Fix:** Auto-scroll only when the user is already near the bottom, invalidate `data-commands` only on a live → terminal transition, and consider sticky positioning or keeping `RUN` higher up for tall forms.

- [ ] **M5. `SyncSettings` overwrites unsaved draft edits when toggling `AUTO-SYNC` or `LIVE CAPTURE`**
  - **Where:** `frontend/src/views/data/SyncSettings.tsx:35, 38-40, 54-57`
  - **Issue:** Toggling either switch runs `save.mutate(...)` and calls `qc.setQueryData(SETTINGS_KEY, d)`, which triggers `useEffect(() => { if (q.data) setDraft(q.data.settings); }, [q.data])` and discards any unsaved edits in `rate`, `allotment`, `eod_ready_time`, etc. Also, clearing numeric inputs coerces `""` to `0` (`Number("")`) without client-side validation blocking `SAVE`.
  - **Fix:** Avoid resetting dirty draft fields when `AUTO-SYNC`/`LIVE CAPTURE` saves, and validate numeric inputs before enabling `SAVE`.

- [ ] **M6. `SyncPanel` tables lack `.table-wrap` and metadata row overflows on narrow screens**
  - **Where:** `frontend/src/views/data/SyncPanel.tsx:37, 65, 89, 98, 123`
  - **Issue:** None of the 4 tables (`Timeframes`, `FailedTasks`, provisional days, agreement) is wrapped in `.table-wrap`, so long error messages or multi-column rows overflow the panel instead of scrolling. Line 123 uses `.row` (no wrap) instead of `.row-wrap`, clipping budget/EOD/last-run metadata on narrower screens.
  - **Fix:** Wrap each table in `<div className="table-wrap">` and switch line 123 to `row-wrap`.

- [ ] **M7. `DataSystemStrip` silently shows `0` counts and `DHAN MISSING` during loading or API error**
  - **Where:** `frontend/src/views/data/DataSystemStrip.tsx:10-46`
  - **Issue:** `statusQ.isPending` and `statusQ.isError` are never checked, so initial loading or a backend error renders `0` instruments, `0` coverage cells, and a red `DHAN MISSING` badge instead of `<Loading />` / `<ErrorCard>`.
  - **Fix:** Handle `statusQ.isPending` (`<Loading />`) and `statusQ.isError` (`<ErrorCard err={statusQ.error} onRetry={...} />`).

- [ ] **M8. Undefined `u-*` utility classes silently break wrapping, clipping, and padding**
  - **Where:**
    - `frontend/src/views/data/HealthPanel.tsx:52`: `u-ws-wrap` (not in `utilities.css` → 60-day coverage glyph strip lacks wrap rule)
    - `frontend/src/views/data/Nifty500HistoryPanel.tsx:39`: `u-maxh-120px` (not in `utilities.css` → 500-symbol list renders unclipped)
    - `frontend/src/views/AccountView.tsx:102`: `u-p-6px-10px` (not in `utilities.css` → reconciliation mismatch banner has zero padding)
    - `frontend/src/views/research/PipelinePanel.tsx:68, 130`: `u-gap-12px`, `u-ws-wrap` (not in `utilities.css`)
  - **Fix:** Add the missing utility classes to `utilities.css` or replace with existing classes (`u-maxh-160px`, `u-p-8px`, `u-gap-10px`, `row-wrap`).

- [ ] **M9. Missing loading and error states in F6 (`HealthPanel`, `RunHistory`, `DataIntegrityPanel`, `IngestPanel`)**
  - **Where:**
    - `frontend/src/views/data/HealthPanel.tsx:309-317`: no `<Loading />` while `q.isPending`
    - `frontend/src/views/data/commands/RunHistory.tsx:107-115`: no `<Loading />` while `q.isPending`
    - `frontend/src/views/DataIntegrityPanel.tsx:71, 73-74, 136-146, 221, 288-294`: `AnomalyChecker` uses `e.currentTarget.previousSibling` DOM lookup and has no loading state; `Actions`/`Universes` lack loading states; `UniverseMembersPreview` hides `rowsQ.isPending`/`isError`
    - `frontend/src/views/data/IngestPanel.tsx:159`: `SymbolSearchHits` ignores `searchQ.isError` and `searchQ.isFetching`
  - **Fix:** Use `<Loading />` / `<ErrorCard>` consistently and use controlled React state in `AnomalyChecker`.

---

## Major — Persistent Chrome, Layout & Navigation

- [ ] **M10. Live table overflows in `F2`, `F7`, and `F13` at `1440×900`**
  - **Where:** Observed live in Playwright at `1440×900`:
    - `F7 LogsView` (`frontend/src/views/LogsView.tsx:52-89`): `DURABLE EVENT LOG` (`+3568px` overflow: `945/4513`) and `LIVE WORKER TELEMETRY & ALERT STREAM` (`+2112px` overflow: `825/2937`) render full raw JSON strings in unclipped `<td>` cells.
    - `F2 StrategyTerminalView` (`frontend/src/views/StrategyTerminalView.tsx`): `STRATEGY LIBRARY` table overflows `+241px` (`929/1170`).
    - `F13 LibraryView` (`frontend/src/views/library/LibraryView.tsx`): main library table overflows `+121px` (`1406/1527`), clipping the rightmost `STRESS` (`STR...`) column at `1440×900`.
  - **Fix:** Truncate/wrap JSON payloads with expand-on-click in `F7`, tighten column widths/padding in `F2` and `F13`, and verify horizontal fit at 1440px.

- [ ] **M11. `.config-form-grid` snaps back to 4 columns at `481px–900px` viewports**
  - **Where:** `frontend/src/styles.css:325-329, 901-903, 1061-1064`
  - **Issue:** Base `.config-form-grid` is 4 columns; `@media (min-width: 901px) and (max-width: 1280px)` sets 2 columns, and `@media (max-width: 480px)` sets 1 column, leaving `481px–900px` at 4 columns and crushing form inputs across F1, F4, F6 Integrity, F8, and F12.
  - **Fix:** Use `@media (max-width: 1280px)` for the 2-column rule (above the `480px` 1-column rule).

- [ ] **M12. `TopBar` telemetry items overlap/clip on `≤1000px` screens & `.telem-secondary` media rule inverts**
  - **Where:** `frontend/src/styles.css:220-225, 910-912`, `frontend/src/components/terminal/TopBar.tsx:124-145` (observed live at `1000×800`: `SYNC` / `DHAN` telemetry overlaps `SYS` button)
  - **Issue:** `.telem-secondary { display: none; }` only applies between `901px–1280px` (reappearing below `900px`), while `.term-topbar` clamps to `max-height: 36px; overflow: hidden` and `.telemetry-strip` hides its scrollbar, clipping `SYNC`/`DHAN`/`SYS` into an unreadable `SY[SYS]` overlap at 1000px.
  - **Fix:** Extend `.telem-secondary { display: none; }` to `@media (max-width: 1280px)`, give `.telemetry-strip` `min-width: 0; flex: 1`, and avoid overlapping fixed-right controls.

- [ ] **M13. `nav.ts` leaves stale view query params (`?f6=`, `?lib=`, `?mode=`) across workspace switches**
  - **Where:** `frontend/src/nav.ts:29-35`, `frontend/src/store/terminalStore.ts:18-22`
  - **Issue:** `searchWithWorkspace` preserves all unrelated search parameters when switching screens, leaving stale `?f6=commands` or `?mode=live&order=123` in the URL when moving to other workspaces.
  - **Fix:** Reset foreign view query params on workspace switch (except explicit cross-links such as `F2 → F4/F1` `?strategy=&preset=`).

- [ ] **M14. `CommandPalette` lacks ArrowUp/ArrowDown selection, focus styles, and accurate descriptions**
  - **Where:** `frontend/src/components/terminal/CommandPalette.tsx:9, 20, 55-64, 113-122`
  - **Issue:** Arrow keys do not navigate results; palette buttons lack `:hover`/`:focus-visible` rules; F2 (`STRATEGY`) and F13 (`LIBRARY`) share identical `"Strategy library"` descriptions; `resolveWorkspace` uses `clean.startsWith("BT")`, matching unrelated queries like `"BTR"` when no command matches.
  - **Fix:** Add keyboard index navigation + focus/hover styles, tighten `BT` matching, and differentiate F2 vs F13 descriptions.

---

## Major — Other Views & M30–M33

- [ ] **M15. Widespread raw UTC timestamps displayed instead of IST**
  - **Where:** Violates `docs/guides/dashboard.md:6` ("Times display in IST (API is UTC)"):
    - `BlotterRiskView.tsx:58`, `blotter/OrderDrawer.tsx:22`, `blotter/RiskPanels.tsx:50, 157, 282`
    - `FleetView.tsx:30`, `fleet/DeploymentDetail.tsx:72, 189, 279`
    - `AccountView.tsx:30, 105, 284` (observed live: `SYNCED 2026-12-06T16:16:37Z`, `2026-12-11T21:54:06.375532Z`)
    - `broker/BrokerCards.tsx:48`, `broker/ReconciliationPanel.tsx:22`
    - `LogsView.tsx:29, 72, 86, 120` (observed live: `BACKGROUND JOBS`, `DURABLE EVENT LOG` `TS (UTC)`, `LIVE WORKER TELEMETRY`), `logs/AlertHistory.tsx:13`
    - `SystemView.tsx:61, 74, 100`, `components/terminal/JobsPanel.tsx:66`
    - `settings/DefaultsTab.tsx:87`, `AlertsTab.tsx:90`, `AdvancedTab.tsx:10-11`
    - `research/ResearchView.tsx:507`, `StrategyTerminalView.tsx:25`
    - `data/CoveragePanel.tsx:36, 70`, `data/GapsQualityPanels.tsx:43-44, 95-98`
  - **Fix:** Format all timestamps through `fmtIstDateTime` / `fmtIstTime` in `utils/istTime.ts`.

- [ ] **M16. `LOAD MORE` pagination wiped every 2–10s by background `refetchInterval`**
  - **Where:** `frontend/src/views/BacktestLabView.tsx:290-295`, `frontend/src/views/FleetView.tsx:159-165`
  - **Issue:** `useEffect` clears `histExtra` / `extraDeps` whenever `historyQ.data` or `depsQ.data` changes; polling (`refetchInterval`) creates a new object reference every few seconds and collapses expanded pages back to page 1.
  - **Fix:** Reset extra pages only when filter state changes, or migrate to `useInfiniteQuery`.

- [ ] **M17. Money arithmetic and styling via `Number()` / unformatted strings instead of `Stat` / `decimal.ts`**
  - **Where:**
    - `frontend/src/views/settings/CapitalPanel.tsx:25-29, 44`: cash buffer computed with `Number(f.live) - Number(f.equity) - Number(f.fno)` (violates `AGENTS.md` rule 7)
    - `frontend/src/views/fleet/DeploymentDetail.tsx:20, 69, 116, 169, 237-239`: `pnlClass` uses `Number(s)` and renders raw unformatted strings `{d.realized}`, `{d.unrealized}`, `{d.equity}`, `₹{dep.capital}`, `{p.avg_price}`, `{f.price}`
    - `frontend/src/views/fleet/DeploymentCard.tsx:214`, `LiveStartDialog.tsx:93-94`, `blotter/RiskPanels.tsx:282`: raw `₹${...}` interpolation
  - **Fix:** Use `<Stat>`, `fmtDec`, `decSign`, and `subDec` from `utils/decimal.ts` / `utils/decimalFormat.ts`.

- [ ] **M18. `LibraryView` `CREATE PAPER` goes to F1 without focusing the created deployment (M31.3)**
  - **Where:** `frontend/src/views/library/LibraryView.tsx:65, 72`
  - **Issue:** `PaperCell` calls `setWorkspace("F1_FLEET")` instead of `focusDeployment(d.deployment_id)`, forcing the user to search for the new deployment manually instead of opening its preflight detail directly.
  - **Fix:** Call `useTerminalStore.getState().focusDeployment(d.deployment_id)`.

- [ ] **M19. Missing error, loading, or confirmation guards across F1–F12**
  - **Where:**
    - `frontend/src/views/InstrumentsView.tsx:55, 122-155`: watchlist delete has no confirmation; `WatchlistDetailPanel` ignores `wlDetailQ.isPending`/`isError`
    - `frontend/src/views/AccountView.tsx:311-314`: `syncAccount` uses an uncleaned `setTimeout(..., 3000)` instead of watching job/query completion (`F11` also triggers a `412` on initial load when `funds` has never been synced—`FUNDS SYNCED NEVER`)
    - `frontend/src/views/blotter/RiskPanels.tsx:322-363`: `GlobalLimitsPanel` ignores `limitsQ.isPending`/`isError`
    - `frontend/src/views/monitor/MonitorView.tsx:146-151`: `RECENT FILLS` ignores `q.isError`
    - `frontend/src/views/settings/ContractNotePanel.tsx:58, 67-82`: `runsQ.isError` ignored; `RECONCILE` lacks `useMutation` pending/disabled guard
    - `frontend/src/views/StrategyTerminalView.tsx:159-167, 294-305`, `views/research/PipelinePanel.tsx:203-220`, `views/logs/ReportPanel.tsx:77-115`, `views/broker/ReconciliationPanel.tsx:141-144`, `views/settings/CalendarTab.tsx`, `CostModelTab.tsx`, `FnoChecksPanel.tsx`, `AdvancedTab.tsx`: missing `<Loading />` states during initial fetch

---

## Minor

- [ ] **m1. Duplicate `RUNNING` badge on active commands in `CommandList`**
  - **Where:** `frontend/src/views/data/commands/CommandList.tsx:30-31` (observed live in Playwright during `data-audit`)
  - **Issue:** Renders both `{c.active_job && <Badge tone="cyan">RUNNING</Badge>}` and `<LastRun run={c.last_run} />`, where `c.last_run.state` is also `"running"`, producing `RUNNING` `RUNNING` `just now`.
  - **Fix:** Suppress `<LastRun />`'s state badge (or skip line 30) when `c.active_job` matches `c.last_run`.

- [ ] **m2. Misleading `1 DAY BEHIND` badge on `NSE holiday calendar`**
  - **Where:** `frontend/src/views/data/HealthPanel.tsx:133`, `frontend/src/utils/dataHealthDisplay.ts` (observed live in Playwright)
  - **Issue:** Every `amber` dataset renders `STATUS_WORD.amber` (`1 DAY BEHIND`), so `NSE holiday calendar` displays `1 DAY BEHIND` right next to `ends in 19 days`.
  - **Fix:** Show `EXPIRING` / `WARN` for calendar/age-based amber rows (or use row-specific status labels).

- [ ] **m3. `CommandForm` / `RecipePanel` label association, confirm wrapping & int validation**
  - **Where:** `frontend/src/views/data/commands/CommandForm.tsx:25, 55, 58, 105-107`, `RecipePanel.tsx:18-20`, `utils/commandForm.ts:29`
  - **Issue:** Multi-choice checkboxes use `<label htmlFor>` pointing to a non-labelable `<span>` instead of `<fieldset><legend>`; typed-confirm `<label>` wraps text + `<input>` inline without flex-column stacking; range hint requires both `min` and `max`; non-numeric `int`/`float` strings lack a client-side error hint.

- [ ] **m4. `CommandList` mounts one `useNow(30_000)` interval per command row (40+ timers)**
  - **Where:** `frontend/src/views/data/commands/CommandList.tsx:8, 31`
  - **Fix:** Lift `useNow(30_000)` once into `CommandList` and pass `now` down as a prop.

- [ ] **m5. `RunConsole` colors `cancelled` / `interrupted` runs red (`neg`) instead of `amber`**
  - **Where:** `frontend/src/views/data/commands/RunConsole.tsx:60` vs `utils/commandRun.ts:5`

- [ ] **m6. `CandlesPanel` & `GapsQualityPanels` header controls clip in `.panel-head` + nested scrollbars**
  - **Where:** `frontend/src/views/data/CandlesPanel.tsx:100-113`, `GapsQualityPanels.tsx:21-29, 31, 89, 131-144`

- [ ] **m7. `BatchProgress` `Idempotency-Key` ref persists across batch selection switches**
  - **Where:** `frontend/src/views/library/BatchProgress.tsx:35-36, 120`
  - **Fix:** Key `<BatchActions key={b.batch_id} b={b} />`.

- [ ] **m8. Inconsistent `PAPER` / `LIVE` and severity badge styling across views**
  - **Where:** `MonitorView.tsx:45, 109, 132` (`paper`/`neg`), `BlotterRiskView.tsx:48` & `DeploymentCard.tsx:45` (`badge-muted`/`badge-neg`), `SystemView.tsx:72` (plain `badge`), `LogsView.tsx:11, 124` (`badge-live` for `warning` instead of `badge-amber`, and `AlertHistory` uses unbadged text).

- [ ] **m9. `SystemPopover` ARIA roles and `Escape` key handling**
  - **Where:** `frontend/src/components/terminal/SystemPopover.tsx:53-98` (uses `role="menu"` without `role="menuitem"`, does not close on `Escape`).

- [ ] **m10. `HelpOverlay` stale shortcut copy & 2-col `.help-grid` on `<480px`**
  - **Where:** `frontend/src/components/terminal/HelpOverlay.tsx:20` (`"Switch sub-tab on the current screen"` should be `"Switch screen in the current mode"`), `styles.css:1198`.

- [ ] **m11. `KillSwitchModal` lacks pending/disabled state on `LAYER 1` / `LAYER 2` buttons**
  - **Where:** `frontend/src/App.tsx:126-127`.

- [ ] **m12. Doc vs UI mismatch in F2 `PipelinePanel`**
  - **Where:** `docs/guides/dashboard.md:107` vs `frontend/src/views/strategy/PipelinePanel.tsx:10` (`HIDDEN_STEP_ACTIONS = new Set(["live", "review"])` leaves `StrategyTerminalView.tsx:323`'s Promotion gate jump unreachable).

- [ ] **m13. Unguarded numeric formatting & missing focus-visible selectors**
  - **Where:** `BacktestResults.tsx:61`, `EquityChart.tsx:32`, `LibraryDetail.tsx:12`, `DrawdownBreakersPanel.tsx:27`; `styles.css:1135, 1260` omits `input[type="checkbox"]:focus-visible`, `summary:focus-visible`, and `button:focus-visible`.

---

## Polish

- [ ] **P1. Remaining static inline styles instead of `utilities.css` / CSS classes** (`docs/guides/dashboard.md:16`): `AccountView.tsx:283`, `ReconciliationPanel.tsx:28`, `DeploymentCard.tsx:75, 150-156`, `StructuresPanel.tsx:36, 146`, `IngestPanel.tsx:43`, `CommandList.tsx:66`, `BlotterRiskView.tsx:56`, `StrategyTerminalView.tsx:348`, `InstrumentsView.tsx:44-48`, `DriftTab.tsx:29-30`, `ResearchView.tsx:57-58`.
- [ ] **P2. Ephemeral filter/selection state on tab or workspace switch:** `BacktestLabView.tsx:552` history filters and `DataPipelineView.tsx:30-40` Explore selections reset instead of using `useUrlState`.
- [ ] **P3. `Universes` edit ergonomics:** `DataIntegrityPanel.tsx:220-296` lacks a `LOAD INTO EDITOR` action when viewing a non-locked universe.
- [ ] **P4. `EventsPanel` array index keys:** `views/settings/EventsPanel.tsx:142-145` uses `key={i}` on editable rows.
- [ ] **P5. Mixed native `window.confirm()` dialogs:** `DataIntegrityPanel.tsx:144, 292`, `StrategyTerminalView.tsx:301`, `BacktestLabView.tsx`, `CostModelTab.tsx:41`, `FnoTab.tsx:194, 286` use `window.confirm()` instead of `<ModalDialog>` / `<TypedConfirm>`.
