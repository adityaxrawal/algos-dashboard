# STATUS

Updated 2026-12-12 (M33 review fixes merged to `dev`; real-run + restart re-attach verified; post-M33 UI audit findings written) · branch `dev` · backend 2,673 tests, Vitest 275, Playwright 35 flows (thread and process isolation).

## What exists

Backtest → paper → live on NSE via Dhan, every parameter chosen in the UI. Two strategy plugins: `reference-sma` (a contract exemplar — **not** a trading recommendation) and
`equity-sleeve` (M20; failed its pre-registered §6.2 test, so not a candidate for paper).

| Milestone | State |
|---|---|
| M0 reset · M1 data layer · M2 broker + RT-01 · M3 account/watchlists · M4 backtest API | done |
| M5 backtest lab + paper trading | done, browser-tested |
| M6 live trading, kill switch, first plugin | built and tested against the **fake Dhan only** |
| M7 strategies one at a time | gate tooling built; needs real elapsed sessions |
| M8–M15 platform-completeness track (sizing, research, data integrity, F&O backtests, portfolio limits + process isolation, Super Order/brackets, scaffold, notebooks, reports) | done and tested against the **fake Dhan only** for live paths; see roadmap |
| M16 follow-ups · **M17 data extension** (NSE archives, point-in-time universe from constituents, official-close check, signal store, 2021–23 holidays) | done; NIFTY 500 change log reviewed 2011→ (see open item 7) |
| **M18 signal research workflow** (signal contract, IC/decay/spread/turnover/cost report, overlap, ledger, register, enforced hold-out; `algod signal-test` / `signal-accept`) | done and tested; no signal pre-registered or accepted yet — see [quant system requirements](quant-system-requirements.md) and [research workflow](../research/README.md) |
| **M19 F&O engine correctness** (settlement at NSE's official close + exercise STT, option spread in ticks, delta on `ctx.contracts`, hedged-spread margin, atomic leg groups) | **done** end to end 2026-12-05: backtest, paper/live leg groups, real-data checks (item 8); open: measure the option spread — M20 run next |
| **M20 equity sleeve** (5 pre-registered signals, QS-STR-01..04 helpers, `equity-sleeve` plugin, `algod strategy-test` §6.2 gate) | signals **done**: momentum-12-1, low-vol-252, high-52w accepted; reversal-5d, intraday-mom-20 fail on costs (code removed 2026-12-05; preregs, reports and ledger rows kept). Strategy **failed** §6.2 (item 9); no plugin to paper |
| **M21 portfolio risk** | **done** 2026-12-08: live-only drawdown breakers (account 15 %, equity 15 %, F&O 20 %) enforced by the deployment monitor; F&O leg groups sized by max loss at expiry (QS-RISK-05); stress replay as §6.2 check 9 (QS-RISK-06); ES 95 % in analytics and drift — see [plan](plan.md) §12 |
| **M22 F&O sleeve** (defined-risk NIFTY credit spreads) | **superseded 2026-12-08** by the strategy library: now strategy L07 of the [plan](plan.md) (owner chose weekly, iron condor + put spread, exit the session before expiry) |
| **M24–M31 strategy library track** (data back-fill, margins/leverage/surveillance, library foundations, 10 strategies, batch §6.2 gate, library screen, funnel) | **plan approved** 2026-12-08 ([plan](plan.md) §5–§7; §10 answers and the F&O sleeve raise to ₹2.5 L in §2). M24 (this plan, docs cleanup) done. **M25 code done, data runs in progress**: NIFTY 50 PIT universe, sourced event calendar 2011→2027, F&O bhavcopies 2011→today and a continuous NIFTY future (no gap > 1 session) are done; NIFTY and BANKNIFTY 1-min options (ATM±10) fetched for all 1,246 sessions 1 Dec 2021 → 8 Dec 2026, no failed requests (finished 2026-12-09; one earlier pause was a Dhan HTTP 429 cooldown, DH-904); the coverage report after completion is still to run (`algod fno-coverage --underlying NIFTY|BANKNIFTY`). Early coverage (R2): L06 only `wing_steps=4` ≥ 95 %; all 18 L07 points 8–72 % — legs leave Dhan's ATM±10 window between entry and exit; owner decision at M28 prereg review. **M26 done except M26.5** (2026-12-08): Dhan margin sheet imported nightly into dated snapshots + DB (migrations v24–v26), intraday leverage (cap 2×, Settings) in backtest and live sizing, ASM/GSM/ESM/SMS entries refused (`SURVEILLANCE_LIST`) and dropped from universes from the snapshot date, data-health row. M26.5 code done 2026-12-09: `algod margin-sample` (futures + naked/hedged shorts, NRML and MIS) → dated snapshot; backtests, gates and paper use the latest sample per underlying by product (run value > sample > Settings), the run warning names the source; the sample run itself is OPS-3 (owner, trading day). Data health also warns 30 days before the official NSE holiday list ends (2026-12-31; 2027 waits for NSE's circular). **M27 done** (2026-12-08): no look-ahead when 5-min signal and 1-min contract bars share a run (engine + paper/live, per-symbol bar intervals); shared index→option-leg helper, session levels, supertrend/vwap_z; machine-readable prereg `gate-spec` (`strategy-test --prereg X` runs from it alone); one gate runner for equity and F&O specs with capital/stops from Settings (new Capital & sleeves panel: 6 L / 3 L / 2.5 L, stops 15/15/20 %); F&O gate = 11 checks (min trades, post-2024-10-01 return, data-coverage pre-check refusing < 95 % points); library catalog service. **M28 built and approved** (preregs approved 2026-12-08, R1–R8 as recommended, all 10 in `registry.json`; gate runs pending data) (branch `feat/m28-strategy-library`, 2026-12-08): 10 plugins (L01–L05 index signal → 1-ITM option; L06 iron fly, L07 condor/put spread as leg groups with max-loss sizing; L08 NIFTY futures trend on every bhavcopy contract 2011 →; L09 stocks-in-play ORB; L10 VWAP reversion), each with a hand-checked golden run on synthetic data and the contract test; per-underlying gate runs (`strategy-test --underlying`); 10 preregs with gate-specs; review decisions R1–R8 ([prereg README](../research/prereg/README.md) §M28). Gates so far (2026-12-08): **L10 FAIL** (gross edge negative before costs), **L08 FAIL** (OOS Sharpe 0.47, PBO 0.75, DD 55 %; one NIFTY lot ≈ 7× the sleeve); L09 running; L01–L07 wait for the option back-fill + coverage report (NIFTY, then BANKNIFTY). A gate's F&O config now takes Settings' margins/spread/exit rules (it crashed L08's first run). **M29 done** (2026-12-08): batch gate runner — migration v27 (`gate_batches`, `gate_runs`), `gate_batch` job (one run per strategy × underlying, cancel/resume, refuses an already-gated prereg and a run whose data is missing), Settings snapshot + hash, LIB-01..08 API, `algod library list|run|show`, compute estimate. `algod bars-backfill` (2026-12-08): resumable intraday bars for a PIT universe (skips what is on disk, fetches only the tail, waits out Dhan 429s, skips a failing stock, `--workers` under a `--rate` cap); L09's 5-min coverage 450 → 644 of 704 once run. Gate memory guard (2026-12-08): L09's first batch run froze a 24 GB Mac (parent + 6 workers each held the bars and built the timeline as a Python set, ~8 GB each); the timeline is now built on int64 (same index, 0.06 s vs 8.7 s on 50 stocks) and the worker count is cut so all copies fit in half the RAM (L09: ~1.8 GB a copy → 3 workers), printed as `memory: …`. Corrected 2026-12-09: the resumed run still swapped (each worker ~4 GB, not the 1.98 GB of bars; 12.4 of 13.3 GB swap) and printed nothing inside a stage for 1.5 h — a copy is now the load's measured memory growth (high-water mark, never below the bars), which gives L09 one in-process run on 24 GB, and every engine run prints `run k/N done · elapsed · ~left`. **M30 done** (2026-12-09, branch `feat/m30-library-ui`): F13 LIBRARY in the BUILD group — strategy rows + one sub-row per underlying sorted by funnel stage (never by Sharpe), coverage per line, verdict and the §6.2 check values, library-wide trials, Run selected → LIB-08 estimate → idempotent batch; batch panel (per-run state, time left, cancel/resume; WebSocket job frames + 3 s poll); gate-run detail (checks with thresholds, folds, grid heatmap, OOS equity, gross vs net, trades, warnings, prereg, ledger, report, OPEN IN F4 as a counted trial). `strategy-test --prereg` records a `gate_runs` row; `algod library import-reports` adds the pre-M30 CLI verdicts once (L08, L10, eq-sleeve). M30.4 hold-out / paper buttons come with M31.2/M31.3. **Gate fix (2026-12-09):** intraday gates scored Sharpe, Deflated Sharpe, PBO and the plateau on per-5-min-bar returns annualised as daily, with the daily risk-free rate taken off every bar — every 5-min strategy would have failed; runs now give one return per IST session (`strategy_gate.session_returns`). Daily gates (L08, eq-sleeve) unchanged; L10's FAIL stands (−99.9 % at 2× costs) with a ledger correction note; L01–L07 and L09 have not been gated yet. **M31.1–M31.2 done** (2026-12-09, branch `feat/m31-funnel`): paper/live warm up from the local store (`warmup_bars` per plugin); the §6.3 hold-out run per prereg and underlying (LIB-09, `algod library holdout`, F13 HOLD-OUT column) after a §6.2 pass, data checked first, judged from `holdout_start` with earlier bars as warm-up, recorded as the ledger `final` row + report + a 'holdout' gate run; F4/F12 stay locked from the hold-out until that run (readable after). **M31.3 done:** paper deployment from a gated line after its hold-out passed (LIB-10, F13 PAPER column): selected params (edits refused), Settings sleeve capital, the spec's timeframe/instruments, stamped with the §6.2 hash; deployments now have a `timeframe` (paper/live used to run every plugin on 5-min bars); fixed the PRC-4 ledger link (no real ledger row ever matched) and DEP-01 dropping `universe`/`source_run_id`. OPS-5 (token renewal routine) is listed before M31.3 in the plan and is still the owner's. **M31.4 done:** paper fills at Dhan's quote touch (measured slippage; before, paper slippage equalled the model by construction); the review's paper checks (STR-08/09/11): measured slippage ≤ 1.5× the baseline's model over ≥ 5 trades, a fresh baseline = the gated config re-run over the paper window (BT `trade_start`), a 'bad' drift flag needs a written explanation stored with the review — verified against the fake Dhan only Migration **v28**: one active deployment per (strategy, mode, config hash), so a strategy's gated underlyings paper-trade side by side. **M31 merged to `dev`** 2026-12-09 (local, not pushed). **M31.5** (live at minimum size) is the owner's, after OPS-1 / OPS-5. |
| **M32 data platform** (raw layer, catalog, shared budget, background sync, live capture, SYN-01..09, sync chip + F6 panel) | **built and tested** 2026-12-10 (branch `feat/m32-data-platform`) against the **fake Dhan REST and fake feed only**: backend 2,041 tests, Vitest 253, Playwright flows + smoke green. Auto-sync and live capture are **off** until the owner switches them on (F6). Open, owner-run: the M32.0 probe on a trading day (decides `ltt_epoch`, intraday gap fill, EOD-ready time, F&O same day), `algod data-freeze-legacy` once, finishing the M25 downloads, then the 5-day soak (M32.28) — see open item 11 |
| **M33 data command console** (F6 tabs, COMMANDS tab, CMD-01..07, HEALTH shortcuts) | **done and verified for real** 2026-12-12 (`feat/m33-data-command-console` + `fix/m33-review` merged to `dev`): every data command and `make data-*` recipe runnable from F6 → COMMANDS (form from the parser, typed confirm + audit for risky ones, detached process groups that survive a server restart, cancel, history joined to `data_runs`, 7-day metrics); FIX / RUN NOW / RERUN from HEALTH; F6 ingest dates in IST. Verified against real NSE & Dhan + live server restart 2026-12-12: `nse-fetch fo_bhavcopy --since-last-ok` via HEALTH FIX (exit 0, 2026-12-11 6,641 rows), `instruments` via Dhan (exit 0, 87,837 NSE_FNO rows), and `data-audit` across a backend `SIGTERM` + restart (`re-attached 1 data command run(s) after restart`, exit 0). Post-M33 UI audit findings in [ui-audit-findings.md](ui-audit-findings.md) (awaiting approval before code fixes) |
| **M23 monitoring** | **done** 2026-12-09 (branch `feat/m23-monitoring`, fake Dhan only): **edge-decay monitor** — the §6.2 gate saves its stitched OOS returns per session under the pass hash; a tested deployment is judged once a session at 15:20 IST against the block-bootstrap 5th–95th band of its cumulative return (from session 10): first breach halves new entries, a second while halved stops with square-off (actor `edge-monitor`, audited, alerted, needs-attention); **report** sleeve P&L with live drawdown vs stop and strategy band positions; **intervention reasons** for pause/resume/stop and a new size factor (DEP-14). No gate run has passed yet, so no deployment has a band today (`NO BAND`) |

Every endpoint in [API reference](../api/reference.md) is implemented (a contract test asserts it).

## Safety gates (all enforced in code, each has negative tests)

- Every order — backtest, paper, live — passes `execution/risk.py`.
- **Live start** needs: `LIVE_TRADING_ENABLED`, all-green pre-flight (token ≥ 2 h, static IP, Dhan kill switch, funds,
  global limits set, market open, platform kill switch off, fresh clean reconciliation, promotion gate), and a
  one-time 60 s `confirm_token` obtained by typing `<strategy> LIVE`.
- **Promotion gate**: ≥ 20 qualifying paper sessions (trading day, ≥ 120 min running, no error) + an approved review.
- **Live minimum size**: 1 lot (derivatives) / ₹50,000 notional until `max_position_value` is raised (audited).
- **Kill switch** L1 engine (pause all, flatten intraday) · L2 broker cancel/close-all · L3 Dhan account switch;
  L2/L3 need typed `KILL`; release needs typed `RELEASE` and, with live exposure, a clean reconciliation.
- Broker auth failure **pauses** the deployment (no retry storm). Reconciliation re-checks every 15 s while live.
- **Drawdown breakers (M21, live only):** account 15 %, equity sleeve 15 %, F&O sleeve 20 % from peak equity, checked
  every 15 s; a trip alerts once, pauses running live deployments in scope and refuses live start/resume until a typed
  `RELEASE-<SCOPE>` with a reason (audited). Paper deployments are never tripped or blocked by them.

## Decisions (user-approved)

Thread-per-deployment isolation (process isolation deferred; API unchanged if added) · restart marks active
deployments `stopped` ("interrupted by restart"), never auto-resumes · `failed → preflight` retry allowed ·
kill switch pauses all and release does not resume · drawdown breakers cover live deployments only (2026-12-08) ·
auto-reload is opt-in (`make api-dev` / `make app-dev`; 2026-12-08) because a restart stops active deployments · IS/OOS split by trade exit date · global limits apply at
deployment start (tighter cap wins) · reference plugin only · tests and docs are **tracked** (changed 2026-12-01; they were gitignored, so CI could not run pytest) · promotion session = ≥ 120 min, no error, 20 days (owner-confirmed) · F&O exchange charges adopted
from secondary sources, flagged unverified.

## Open / external (cannot be closed from code)

1. **Real-broker verification.** Only read-only history calls have touched the real Dhan API (2026-12-01, data-basis checks); no order, position, kill-switch or live-feed call has. First live use: Dhan sandbox
   or ₹-minimum size, watching F9/F5, with the kill switch within reach.
2. **Dhan data basis (verified live 2026-12-01).** Prices adjusted for splits/bonuses; daily volume raw (handled by M11); dividend adjustment untested. Re-verify if Dhan changes its history API.
3. **Cost rates.** Equity brokerage/STT/stamp/SEBI/GST/exchange charge and DP charge verified against dhan.co/pricing
   (2026-12-01). F&O verified 2026-12-05 against NSE circulars: exchange charges NSE/FA/73061 (futures ₹182.99, options ₹3,552.99 per crore
   from 1 Mar 2026), STT NSE/FATAX/73524 (futures 0.05 %, option sale 0.15 %, exercise 0.15 % of intrinsic); Dhan's ₹20 on expired/exercised
   options. Today's rates apply to all history (owner decision). **Unverified:** F&O stamp duty (secondary source only) and physical-delivery
   brokerage. Reconcile against a real contract note (F8 → Advanced).
4. **M7 elapsed time.** Promotion needs 20 real paper sessions per strategy; the platform only counts them.
5. **CI** runs lint, import sweep, strategy-agnostic check, OpenAPI drift, Vitest, build, Playwright and pytest (advisory
   pip-audit/npm-audit). `tests/` (now `backend/tests/`) and `docs/` are tracked since 2026-12-01.
6. F&O in PAPER/LIVE is built (M16; fake Dhan only): contracts from the Dhan master, option-chain OI/IV, short-option margin, expiry exits. Not built: Greeks/payoff screens; auto-adopting a held contract that left the strike window after a restart. F&O reference data (lot sizes, expiry rules) can now be cross-checked against the Dhan master (F8 → FNO → VERIFY NOW) for CURRENT values; earlier history stays UNVERIFIED until confirmed against NSE circulars.
   (Sizing, fill model and the strategy stop toolkit exist since M8; optimiser, walk-forward, overfitting statistics and Monte Carlo since M9.) physical-delivery brokerage in the cost model.

7. **M17 research data.** (a) **Done 2026-12-04.** The full back-fill (`make data-nse`,
   `make data-dhan`, `make data-releases`) finished and `make data-check` ran (`data/reports/data-check-2026-12-04.txt`).
   Every NSE dataset has every weekday of its range attempted, no duplicate keys, and one error left:
   bhavcopy_legacy 1995-09-06, which NSE serves as an empty file. The 244 errors the back-fill left were 100 HTTP 403s
   (a temporary NSE block in 2010, cleared on re-fetch) and 144 layouts the parsers did not know (fixed with fixtures).
   Remaining quality flags are in NSE's own numbers: participant OI TOTAL long ≠ short by 1 contract (2015–16 mostly),
   7 inconsistent index OHLC rows (mostly Nifty50 USD), 2 duplicate index_close keys, 1 out-of-range delivery value.
   Official-close check against the real Dhan bars: NIFTY and BANKNIFTY 2012-06-01→2026-12-02, 3,564 days, 0 mismatches
   at 0.5 %; Dhan has 28 extra days (special sessions). Dhan: all 500 NIFTY 500 stocks + NIFTY, BANKNIFTY, INDIAVIX have
   daily (to the 2026-12-02 session) and 5-minute bars (2021-12 → 2026-12-03, Dhan's 5-year limit), no duplicate
   timestamps. Press releases: every day 2005-01-01→2026-12-04 scanned, 0 errors, 1,180 PDFs; 17 have no extractable
   text (scanned images); see (b).
   (b) **NIFTY 500 change log — reviewed 2026-12-04, saved as `changes.csv`.** `constituents-extract` reads all
   1,180 releases: the 2018-on layout and the 2011–2017 layouts (lettered and `A.` part headings, wrapped rows,
   "effect from"/"close of" dates, tables printed after both headings), same-day `_N` releases, and skips the March
   2020 review NSE voided (`VOIDED_RELEASES`). Draft: 1,671 changes from 2011-02-08. Releases before 2011 list company
   names without symbols and are not used. The 17 image-only PDFs (2018–2024, `_N` copies included) were read by eye:
   none changes NIFTY 500 (the 23 Aug 2021 review in that set was restated in full, as text, on 15 Sep 2021). The review is recorded in
   `corrections.csv` (copy: `docs/reference/nifty500-corrections.csv`), each row with its release and reason: 3
   revoked changes dropped (IREDA/VGUARD 2024-03, IDEA 2024-09), 83 added (Prism Johnson for IDEA; TATAMTRDVR
   cancelled; 4 renames NSE's `symbolchange.csv` lacks: PHILIPCARB→PCBL, BURGERKING→RBA, WABCOINDIA→ZFCVINDIA; 2011–2014
   releases whose tables have no symbols or whose text is garbled, symbols checked against that day's bhavcopy; and one
   inferred: JINDALSAW back in from 2012-04-27, when it joined CNX 200). `algod constituents-apply nifty500` rebuilds
   `changes.csv` (1,751 changes) from the draft and the corrections. `constituents-check`: 2 conflicts left, 500
   members at 2011-02-08. **Open, not resolvable from the releases on file:** BALKRISIND was added 2012-09-28 and again
   2015-09-28 with no exit between, and MUNJALSHOW was removed 2011-03-25 and again 2016-04-01 with no return between;
   no 2011–2016 release we hold has the missing row (the archive has month gaps, e.g. Sep and Dec 2013). Effect:
   BALKRISIND counts as a member 2012-09→2015-09 and MUNJALSHOW is absent 2011-03→2016-04.
   `algod constituents-build nifty500 --from 2011-03-01` (now following NSE renames) gives `nifty500-pit`: 1,190
   symbols, 0 inferred changes, 4 warnings (the 2 conflicts), 500–502 members on every date (NSE's own list has 501
   today). 689 of those symbols have no Dhan daily bars (delisted or renamed; Dhan serves current listings only);
   since (f) they are built from NSE bhavcopy.
   (c) Holidays 2021–2023 and four special closures (2024-01-22, 2024-05-20, 2024-11-20, 2026-01-15) were derived
   from the NSE archive on 2026-12-03, not read from circulars. 2022–2023 Muhurat sessions match Dhan bars; 2021 is unverified.
   (d) NSE served an Excel file for the 2022-08-08 bhavcopy; that day has no delivery data.
   (e) **Re-verified 2026-12-04 (evening).** `make data-check`: every weekday of every NSE dataset's range attempted,
   0 errors except the empty 1995-09-06 file; close check 3,581 days, 0 mismatches. Fixed today: (1) `fetch-history`
   replaced daily files instead of topping them up, so `make data-update` cut 118 histories (NIFTY, BANKNIFTY,
   INDIAVIX, stocks A–C) to 5 bars; it now appends (full re-fetch if Dhan re-adjusted the overlap) and the 118 were
   re-fetched in full. All 504 daily series end 2026-12-03, all 504 five-minute series 2026-12-04, no duplicates, no
   bad OHLC. (2) NSE archives skipped weekend sessions: 43 found (16 from Dhan's index bars 2012–2026, 27 by probing
   NSE 1995–2012, e.g. Budget Saturdays, Muhurat Sundays, the 2010-05-16 gold-ETF session) and stored for every
   dataset; archive ranges now include the calendar's weekend special sessions. **Source gaps that stay:** NSE has
   no index-close file for 12 trading days 2013–2016 (Dhan has them); Dhan lacks 286 symbol-days on which NSE shows
   trades (FACT 158 in 2002–03, AARTIIND 86, ANANTRAJ 12, CANBK 8 weekend sessions, 22 others); the 2 duplicate
   index_close keys are in NSE's files (2014-09-15 GSEC10 repeated; 2013-02-08 two indices both named "CNX Alpha").
   (f) **QS-DATA-02 prices (2026-12-04).** `algod nse-prices` (run by `make data-update` / `data-dhan`):
   - Builds daily bars from NSE bhavcopy (EQ > BE > BZ, following renames unless the old symbol stopped trading
     > 30 days before) for the 689 members Dhan lacks; `source = nse`. The research panel now finds all 1,190 symbols.
   - NSE's `prev_close` is not adjusted on ex-dates, so splits/bonuses are inferred from prices (ISIN change, or a gap
     beyond the 20 % band) and snapped to standard ratios; demergers keep the measured gap. Not detectable: 1:4/1:5
     bonuses, rights issues, dividends (the same events Dhan adjusts and NSE-built series do not). ADANIENT's 2015
     demerger is listed by hand (`KNOWN_ACTIONS`): NSE's file opens it at the old price.
   - Repairs Dhan's own daily history against NSE: 59 series, 85 level breaks (e.g. 13 stocks halved on
     2007-01-02, RELIANCE on 2005-01-03, demergers Dhan left unadjusted such as JSL 2015, BAJAJHLDNG 2008, CESC
     2018, a bonus adjusted twice at SUNDARMFIN 2012) and 230 bad days (BSOFT before 2014 alternates between two
     price levels; one-day errors on 2007-06-22). Changed rows carry `source = dhan+nse`. Fake Dhan jumps (≥ 15 %
     where NSE moved < 15 %): 192 → 3, the 3 being real undetectable bonuses/rights where Dhan is right. Moves
     > 50 % within a year of membership are all real (YESBANK 2020, DHFL 2018, Jet Airways 2019, ...).
   - Idempotent (a second run changes nothing); originals kept in `data/backups/daily-2026-12-04/`.

8. **M19 F&O engine — done end to end (2026-12-05).** Verified on real data, and what stays open:
   - **Settlement** at NSE's official close: equal to NSE's own final settlement price on every NIFTY (262) and BANKNIFTY (180) expiry
     Dec 2021–Dec 2026 (`algod fno-expiry-check`). Settles on the run's last bar of expiry day, shorts first (a strike that left Dhan's
     window no longer settles early — found on real data). End-to-end probe on cached Dhan options, 8 expiries 2022–2026 incl. the
     Jan 2025 lot steps and the Muhurat-shifted 20 Oct 2025: every settlement at intrinsic at 15:29, lots per contract, hedged entry counted.
   - **Dhan expiry-day data** (NIFTY, expiry day + day before, ATM±2 CE/PE, 1-min, 262 expiries, cached for backtests): no missing
     series, no early end, every series on expiry day is the expiring contract (2,756 closes vs intrinsic: median ₹0.05). Dhan adds up to
     10 bars stamped 15:30–15:39: **dropped** from contract bars (owner decision 2026-12-05; raw cache keeps them). Near the close
     Dhan's `spot` already shows the official close, not the live index — don't use `spot` after ~15:25 as a live level.
   - **Reference data**: NIFTY/BANKNIFTY expiry rules match every settled expiry; lot sizes keyed by contract expiry, verified from NSE
     circulars FAOP/47854, 56233, 61415, 64625 and the bhavcopy (migrations 18–19). FINNIFTY, MIDCPNIFTY, stocks, and anything before
     Apr 2021 (lots) / Dec 2021 (rules) stay unverified seeds. A far quarterly traded before its mid-life lot switch gets the later lot.
   - **Leg groups** all-or-none in backtest, paper and live (pre-check incl. Dhan `/margincalculator/multi`, BUY legs first,
     cancel-and-unwind, alerts) — tested against the paper broker and the fake Dhan only; no real order has been sent (item 1).
   - **Option spread — measured (OPS-2, done 2026-12-11).** `algod option-spreads` (20 samples, ATM±5) ran 2026-12-10 ~10:00 and
     2026-12-11 12:30 and 14:45: 2,640 quotes. Median **NIFTY 6 ticks** (p75 10), **BANKNIFTY 57 ticks** (p75 72), steady across
     the three windows and by moneyness, against the 2-tick default. Set 2026-12-11 in Settings → F&O per underlying (NIFTY 6,
     BANKNIFTY 57; the global 2 stays the fallback), so every F&O gate from then on pays half of it per fill.
   - **Coverage (R2, 2026-12-11)** after the full option back-fill (`fno-coverage-{NIFTY,BANKNIFTY}-2026-12-11.json`): no L06 or
     L07 point reaches 95 % (L06 best: NIFTY wings 4 at 94.07 %; L07 NIFTY ≤ 66 %, BANKNIFTY ≤ 39 %), legs leaving Dhan's ATM±10.
     Owner: **L07 set aside** (recorded in its prereg; no run, no trials); **L06 to be re-preregistered with wings 2–3** (probes
     `L06 wing_steps=2/3` added; their coverage comes from the next `fno-coverage` run).
   - **Approximations kept:** hedged margin is the strike-gap worst case, not SPAN; F&O stamp duty secondary-sourced (item 3).

9. **M20 equity sleeve — result (2026-12-05).** Preregs in `docs/research/prereg/` (owner-approved, committed before
   any test); runs in `docs/research/ledger.md`, reports in `docs/research/reports/`. Research window 2011-03-01 →
   2025-11-30; hold-out from 2025-12-01 untouched.
   - **Signals (§6.1):** momentum-12-1 IC 0.060 t 4.35, low-vol-252 IC 0.055 t 3.30, high-52w IC 0.056 t 3.60 — all
     folds positive, net spread positive, pairwise correlation ≤ 0.58: accepted by the owner. reversal-5d (net −0.43 %
     a week, half-life 2 days) and intraday-mom-20 (t 6.4 but net −0.28 % a day after a full MIS round trip) fail.
     The intraday signal first showed a false pass from an evaluator cost bug (fixed; ledger correction row).
     **Code for the two failed signals removed 2026-12-05 (owner request; last in `351639a`).** Their preregs,
     reports and ledger rows stay as the research record, and they still count as trials.
   - **Strategy `eq-sleeve` variant M (§6.2): FAIL.** 27-point grid + 5-fold rolling walk-forward over 1,139 members:
     OOS net Sharpe 0.27 (≥ 0.8), PBO 0.39 (≤ 0.2), max drawdown 21.8 % OOS / 19.6 % full window (≤ 10 %). Passes:
     Deflated Sharpe 0.96 (32 trials), 2× costs, plateau, 3/3 sub-periods, 2,257 position-periods. Best in-sample grid
     Sharpe ≈ 0.67 — momentum/low-vol/52-week-high in a long-only 8–12-name book earns a return (≈ 13–15 %/yr gross of tax) but not at
     the risk the sleeve allows. Per the prereg this closes eq-sleeve; no hold-out run.
   - **Direction from the owner (2026-12-05):** no more stand-alone signal batches. Work strategy-first: pick a strategy
     that can meet the constraints, build and test the signal it needs as one step inside it, then test the strategy.
     First pick was defined-risk NIFTY credit spreads (M22); since 2026-12-08 it is one of ten strategies in the library ([plan](plan.md) §6, L07).
   - **Not done in M20:** the acceptance "one plugin passes §6.2–6.3; enters M7 paper". A new attempt (e.g. volatility
     targeting, a different construction, or a different drawdown bar) is a new prereg and an owner decision; its
     hold-out would also need the M21 stress replay (built 2026-12-08; `algod strategy-test` now runs it).
   - Platform changes: signal `returns`/`product` (intraday basis and costs); research runs hand the benchmark to the
     strategy; `validate_request(enforce_limits=False)` for the CLI only; plugin contract data covers declared warm-up.

10. **Data pipeline and live warm-up gaps (found 2026-12-05, not fixed).**
   - ~~The nightly LaunchAgent fetches NSE files only~~ — **fixed (F2, 2026-12-05):** `algod nightly` (LaunchAgent
     `com.algod.nightly`, 22:00 IST) also fetches Dhan daily/5-minute bars and writes a status file; the dashboard's data-health
     screen and a daily email show a stale dataset or a failed run. **Still open:** the agent is not installed on this Mac, and
     the Dhan access token is renewed by hand (the health screen shows its expiry; there is no automatic renewal).
   - Paper/live do not read the nightly store: the trading loop polls Dhan quotes every few seconds and builds bars,
     and warms up from Dhan at start. But daily warm-up is 90 days (`execution/runner.py`, `daily_warmup_days`), too
     short for 12-month signals (momentum-12-1, high-52w). **Fixed (M31.1, 2026-12-09):** warm-up reads the local bar
     store first (daily and `<n>m` intraday) and asks Dhan only from the last stored day on; its length is the plugin's
     `warmup_bars` (default 90 days); fut-trend warms up `3 × ema_n + atr_n` daily bars.

12. **Operations, 2026-12-10.** OPS-3 done: `margin-sample` at 11:38 IST in session — NIFTY futures 11.4 %, short option 11.7 %;
   BANKNIFTY 11.3 % / 11.4 %; MIS = NRML for both (Settings defaults were 12 % / 15 %). OPS-4 done: `com.algod.nightly` installed
   since 2026-12-08; its 2026-12-09 run failed only on the Dhan steps (`DH-901`, token expired at 22:00). OPS-5 documented
   (runbook § Dhan token renewal: by hand, 08:00–09:00 IST each trading day). M25.9 code done: `make data-check` adds the
   continuous NIFTY future, the NIFTY 50 change-log check and data health (new rows: F&O margin sample, event calendar);
   the run is the owner's. NSE's 2027 holiday circular was not out on 2026-12-10.

11. **M32 data platform — not yet run for real (2026-12-10).** Every M32 path is verified against the fakes only; no
   real Dhan WebSocket connection has been made. Before switching on (runbook §Data sync and live capture): finish the
   M25 downloads (old limiter; both together could exceed 5 req/s), run `algod data-freeze-legacy` once, run
   `algod dhan-probe` on a trading day and set the probe-dependent settings from it (until then: LTT read as IST-as-UTC,
   intraday gap fill off, EOD-ready 16:15, F&O extended after expiry). Then the M32.28 soak: 5 trading days with the app
   running, recording each day: catch-up done before 09:15, live minutes ≥ 99 % of official for the live universe,
   close within one tick on ≥ 99 % of minutes (F6 agreement), EOD replacement done, no 429 cooldown, no budget overrun.

## Known caveats

- **Dhan Super Order (live)** is built and tested against the fake Dhan only; whether `GET /orders/{id}` reports a super order's entry leg (used for fill tracking) is unverified, so the periodic broker reconcile is the backstop.

- **Process isolation** is the default (`DEPLOYMENT_ISOLATION=process`, switched 2026-12-02) but is verified only against the fake Dhan; `thread` remains available as a fallback.

- Paper/live fills for a stopped-with-hold deployment are restored from the per-deployment journal on next start.
- `SIMULATED_FEED=true` gives an always-in-session clock and random-walk quotes (demo/e2e only; opt-in).
- The Playwright suite and `backend/scripts/e2e_server.py` force every `DhanClient` onto the in-process fake and never read `.env`.
