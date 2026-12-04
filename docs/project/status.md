# STATUS

Updated 2026-12-04 · branch `dev` · backend 726 tests, Vitest 32, Playwright 16 flows (thread and process isolation).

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
| M16 follow-ups · **M17 data extension** (NSE archives, point-in-time universe from constituents, official-close check, signal store, 2021–23 holidays) | done; quant system track M18–M23 next — see [quant system requirements](quant-system-requirements.md) |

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

7. **M17 research data — needs the owner.** (a) **Done 2026-12-04.** The full back-fill (`make data-nse`,
   `make data-dhan`, `make data-releases`) finished and `make data-check` ran (`data/reports/data-check-2026-12-04.txt`).
   Every NSE dataset has every weekday of its range attempted, no duplicate keys, and one error left:
   bhavcopy_legacy 1995-09-06, which NSE serves as an empty file. The 244 errors the back-fill left were 100 HTTP 403s
   (a temporary NSE block in 2010, cleared on re-fetch) and 144 layouts the parsers did not know (fixed with fixtures).
   Remaining quality flags are in NSE's own numbers: participant OI TOTAL long ≠ short by 1 contract (2015–16 mostly),
   7 inconsistent index OHLC rows (mostly Nifty50 USD), 2 duplicate index_close keys, 1 out-of-range delivery value.
   Official-close check against the real Dhan bars: NIFTY and BANKNIFTY 2012-06-01→2026-12-02, 3,564 days, 0 mismatches
   at 0.5 %; Dhan has 28 extra days (special sessions). Dhan: all 500 NIFTY 500 stocks + NIFTY, BANKNIFTY, INDIAVIX have
   daily (to the 2026-12-02 session) and 5-minute bars (2021-12 → 2026-12-03, Dhan's 5-year limit), no duplicate
   timestamps. Press releases: every day 2005-01-01→2026-12-04 scanned, 0 errors, 1,180 PDFs; 15 have no extractable
   text (probably scanned images), so changes in them must be read by hand.
   (b) NIFTY 500 change log (re-drafted 2026-12-04 from all 1,180 releases, snapshot 2026-12-04):
   `algod constituents-extract` drafted 905 changes (`changes_draft.csv`, 26 notes in `review.csv`) and
   `algod constituents-check` reports 48 conflicts (`conflicts.csv`). The March 2020 review NSE voided on 2020-05-13
   (releases 18-02, 12-03 and 19-03-2020) is skipped by the extractor (`VOIDED_RELEASES`; NIFTY 50 and NIFTY Bank
   excepted, as NSE did) and noted in `review.csv`. 1 conflict is a garbled row (symbol "1", 2009-12-22). Pre-2018
   releases yield only 19 changes (the extractor reads the 2018-on layout; 2016–2017 yield none), so history before
   2018 is not usable from the draft. Without the garbled row and pre-2018 rows: 886 changes,
   40 conflicts from 2018-04-02, 513 members at the start (13 removals missing). Of the 40, 2 are the IREDA/VGUARD
   revocation of 2024-03-19; most of the rest are adds with no later removal (small caps that left, or renames not
   in symbolchange.csv). Downloading every release did not reduce them: they are missing parses or renames, not
   missing files. The owner reviews and saves `changes.csv`; until then universe history starts at the first snapshot.
   (c) Holidays 2021–2023 and four special closures (2024-01-22, 2024-05-20, 2024-11-20, 2026-01-15) were derived
   from the NSE archive on 2026-12-03, not read from circulars. 2022–2023 Muhurat sessions match Dhan bars; 2021 is unverified.
   (d) NSE served an Excel file for the 2022-08-08 bhavcopy; that day has no delivery data.

## Known caveats

- **Dhan Super Order (live)** is built and tested against the fake Dhan only; whether `GET /orders/{id}` reports a super order's entry leg (used for fill tracking) is unverified, so the periodic broker reconcile is the backstop.

- **Process isolation** is the default (`DEPLOYMENT_ISOLATION=process`, switched 2026-12-02) but is verified only against the fake Dhan; `thread` remains available as a fallback.

- Paper/live fills for a stopped-with-hold deployment are restored from the per-deployment journal on next start.
- `SIMULATED_FEED=true` gives an always-in-session clock and random-walk quotes (demo/e2e only; opt-in).
- The Playwright suite and `scripts/e2e_server.py` force every `DhanClient` onto the in-process fake and never read `.env`.
