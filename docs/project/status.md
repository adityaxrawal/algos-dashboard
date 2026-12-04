# STATUS

Updated 2026-12-05 · branch `feat/m19-fno-engine` · backend 825 tests, Vitest 138, Playwright 16 flows (thread and process isolation).

## What exists

Backtest → paper → live on NSE via Dhan, every parameter chosen in the UI. One reference strategy plugin
(`reference-sma`, a contract exemplar — **not** a trading recommendation).

| Milestone | State |
|---|---|
| M0 reset · M1 data layer · M2 broker + RT-01 · M3 account/watchlists · M4 backtest API | done |
| M5 backtest lab + paper trading | done, browser-tested |
| M6 live trading, kill switch, first plugin | built and tested against the **fake Dhan only** |
| M7 strategies one at a time | gate tooling built; needs real elapsed sessions |
| M8–M15 platform-completeness track (sizing, research, data integrity, F&O backtests, portfolio limits + process isolation, Super Order/brackets, scaffold, notebooks, reports) | done and tested against the **fake Dhan only** for live paths; see roadmap |
| M16 follow-ups · **M17 data extension** (NSE archives, point-in-time universe from constituents, official-close check, signal store, 2021–23 holidays) | done; NIFTY 500 change log reviewed 2011→ (see open item 7) |
| **M18 signal research workflow** (signal contract, IC/decay/spread/turnover/cost report, overlap, ledger, register, enforced hold-out; `algod signal-test` / `signal-accept`) | done and tested; no signal pre-registered or accepted yet — see [quant system requirements](quant-system-requirements.md) and [research workflow](../research/README.md) |
| **M19 F&O engine correctness** (settlement at NSE's official close + exercise STT, option spread in ticks, delta on `ctx.contracts`, hedged-spread margin, atomic leg groups) | done for **backtests** and tested (`test_m19_fno_engine.py`); open item 8 — M20–M23 next |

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

## Decisions (user-approved)

Thread-per-deployment isolation (process isolation deferred; API unchanged if added) · restart marks active
deployments `stopped` ("interrupted by restart"), never auto-resumes · `failed → preflight` retry allowed ·
kill switch pauses all and release does not resume · IS/OOS split by trade exit date · global limits apply at
deployment start (tighter cap wins) · reference plugin only · tests and docs are **tracked** (changed 2026-12-01; they were gitignored, so CI could not run pytest) · promotion session = ≥ 120 min, no error, 20 days (owner-confirmed) · F&O exchange charges adopted
from secondary sources, flagged unverified.

## Open / external (cannot be closed from code)

1. **Real-broker verification.** Only read-only history calls have touched the real Dhan API (2026-12-01, data-basis checks); no order, position, kill-switch or live-feed call has. First live use: Dhan sandbox
   or ₹-minimum size, watching F9/F5, with the kill switch within reach.
2. **Dhan data basis (verified live 2026-12-01).** Prices adjusted for splits/bonuses; daily volume raw (handled by M11); dividend adjustment untested. Re-verify if Dhan changes its history API.
3. **Cost rates.** Equity brokerage/STT/stamp/SEBI/GST/exchange charge and DP charge verified against dhan.co/pricing
   (2026-12-01). **Unverified:** F&O exchange charges (now **modelled at the secondary-source 1.83 / 35.53 per lakh** from 1 Mar 2026,
   adopted on the owner's decision; primary circular unread), F&O STT (0.05 % / 0.15 % from 1 Apr 2026) and physical-delivery brokerage — NSE PDFs were
   unreadable. Reconcile against a real contract note (F8 → Advanced).
4. **M7 elapsed time.** Promotion needs 20 real paper sessions per strategy; the platform only counts them.
5. **CI** runs lint, import sweep, strategy-agnostic check, OpenAPI drift, Vitest, build, Playwright and pytest (advisory
   pip-audit/npm-audit). `tests/` and `docs/` are tracked since 2026-12-01.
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

8. **M19 F&O engine (2026-12-05).** Backtest-only parts, and what was not checked:
   - **Settlement** uses the NSE `index_close` archive (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, NIFTYNXT50 mapped, old names included). Exercise STT is
     0.15 % of intrinsic per the owner spec — the rate's primary circular is unread, like the other F&O STT rates (item 3). Dhan's ₹20 per
     exercised/assigned option is not modelled.
   - **Option spread** default of 2 ticks is a judgement call, not measured: check it against real bid-ask before trusting cheap-option results.
   - **Hedged margin** is a worst-case approximation (strike gap), not SPAN; a hedge bought after the short gives no benefit.
   - **Leg groups** are all-or-none with unwind in backtests only. Paper/live send a group's BUY legs first, one order at a time; a live
     partial failure leaves the filled legs open for the strategy to handle.
   - **Expiry-day gaps on real data** (open question 2 of the requirements) not checked: no expired-option history is cached yet; a backtest
     that fetches it reports `expiry_day_bars_missing` in its warnings.

## Known caveats

- **Dhan Super Order (live)** is built and tested against the fake Dhan only; whether `GET /orders/{id}` reports a super order's entry leg (used for fill tracking) is unverified, so the periodic broker reconcile is the backstop.

- **Process isolation** is the default (`DEPLOYMENT_ISOLATION=process`, switched 2026-12-02) but is verified only against the fake Dhan; `thread` remains available as a fallback.

- Paper/live fills for a stopped-with-hold deployment are restored from the per-deployment journal on next start.
- `SIMULATED_FEED=true` gives an always-in-session clock and random-walk quotes (demo/e2e only; opt-in).
- The Playwright suite and `scripts/e2e_server.py` force every `DhanClient` onto the in-process fake and never read `.env`.
