# python-doctor findings

- Tool: python-doctor 2026.5.11 (from `.venv`; the `python-doctor-plugins` marketplace was not available, so the CLI was run directly)
- Scope: `backend/` · Mode: read-only scan (no `--fix`)
- **Score: 52/100 (Needs Work)**

| Category | Score | Findings |
|---|---|---|
| security | 13/25 | 20 |
| lint | 20/20 | 0 |
| complexity | 0/15 | 133 |
| structure | 0/10 | 10 |
| imports | 5/5 | 0 |
| exceptions | 9/10 | 1 |
| zen | 4/15 | 99 |

> Triage note: bandit B311/B105/B106 hits are likely false positives (jitter via `random`, token-*name* constants). Verify before changing. Complexity/zen items are refactor candidates, not bugs. Per CLAUDE.md, work one milestone at a time and keep `make verify` green.

## security (20)

- [x] `bandit/B311` (low) backend/src/algo_dashboard/data/dhan_client.py:199 — Standard pseudo-random generators are not suitable for security/cryptographic purposes. — **false-positive (retry jitter)**
- [x] `bandit/B311` (low) backend/src/algo_dashboard/data/dhan_client.py:206 — Standard pseudo-random generators are not suitable for security/cryptographic purposes. — **false-positive (retry jitter)**
- [x] `bandit/B311` (low) backend/src/algo_dashboard/data/dhan_feed.py:100 — Standard pseudo-random generators are not suitable for security/cryptographic purposes. — **false-positive (reconnect jitter)**
- [x] `bandit/B608` (medium) backend/src/algo_dashboard/data/live_store.py:88 — Possible SQL injection vector through string-based query construction. — **false-positive (constant migration SQL; executescript takes no params)**
- [x] `bandit/B608` (medium) backend/src/algo_dashboard/data/live_store.py:142 — Possible SQL injection vector through string-based query construction. — **false-positive (literal fragments, values bound)**
- [x] `bandit/B311` (low) backend/src/algo_dashboard/db/connection.py:50 — Standard pseudo-random generators are not suitable for security/cryptographic purposes. — **false-positive (lock-retry jitter)**
- [x] `bandit/B311` (low) backend/src/algo_dashboard/db/connection.py:77 — Standard pseudo-random generators are not suitable for security/cryptographic purposes. — **false-positive (lock-retry jitter)**
- [x] `bandit/B311` (low) backend/src/algo_dashboard/db/connection.py:96 — Standard pseudo-random generators are not suitable for security/cryptographic purposes. — **false-positive (lock-retry jitter)**
- [x] `bandit/B106` (low) backend/src/algo_dashboard/execution/dhan_live.py:225 — Possible hardcoded password: '' — **false-positive (empty placeholder; auth in DhanClient)**
- [x] `bandit/B311` (low) backend/src/algo_dashboard/execution/feed.py:266 — Standard pseudo-random generators are not suitable for security/cryptographic purposes. — **false-positive (seeded simulated feed)**
- [x] `bandit/B403` (low) backend/src/algo_dashboard/execution/isolated.py:27 — Consider possible security implications associated with pickle module. — **false-positive (no untrusted unpickling here)**
- [x] `bandit/B301` (medium) backend/src/algo_dashboard/execution/isolated.py:112 — Pickle and modules that wrap it can be unsafe when used to deserialize untrusted data, possible security issue. — **false-positive (self round-trip of in-memory exception)**
- [x] `bandit/B105` (low) backend/src/algo_dashboard/ops/preflight.py:81 — Possible hardcoded password: 'False' — **false-positive (check-name key)**
- [x] `bandit/B105` (low) backend/src/algo_dashboard/services/alerts.py:15 — Possible hardcoded password: 'True' — **false-positive (event-toggle key)**
- [x] `bandit/B105` (low) backend/src/algo_dashboard/services/broker.py:132 — Possible hardcoded password: 'invalid' — **false-positive (error label)**
- [x] `bandit/B105` (low) backend/src/algo_dashboard/services/fno_checks.py:27 — Possible hardcoded password: '0' — **false-positive ('pass' status rank)**
- [x] `bandit/B105` (low) backend/src/algo_dashboard/services/gate_import.py:25 — Possible hardcoded password: 'True' — **false-positive ('pass' verdict label)**
- [x] `bandit/B105` (low) backend/src/algo_dashboard/services/research_pipeline.py:116 — Possible hardcoded password: 'done' — **false-positive ('pass' decision label)**
- [x] `bandit/B311` (low) backend/tests/test_m32_21_live_bars.py:165 — Standard pseudo-random generators are not suitable for security/cryptographic purposes. — **false-positive (seeded test data)**
- [x] `bandit/B311` (low) backend/tests/test_m32_21_live_bars.py:184 — Standard pseudo-random generators are not suitable for security/cryptographic purposes. — **false-positive (seeded test data)**

## exceptions (1)

- [x] `exceptions/silent` (medium) backend/src/algo_dashboard/data/dhan_feed.py:122 — except Exception: pass (silently swallowed) — **fixed (close failure now logged at debug, redacted; test added)**

## structure (10)

- [ ] `structure/large-file` (medium) backend/src/algo_dashboard/api.py:0 — 1107 lines (consider splitting)
- [ ] `structure/large-file` (medium) backend/src/algo_dashboard/cli.py:0 — 1712 lines (consider splitting)
- [ ] `structure/large-file` (medium) backend/src/algo_dashboard/backtest/engine.py:0 — 1508 lines (consider splitting)
- [ ] `structure/large-file` (medium) backend/src/algo_dashboard/execution/runner.py:0 — 1588 lines (consider splitting)
- [x] `structure/large-file` (medium) backend/src/algo_dashboard/db/migrations.py:0 — 1263 lines (consider splitting) — **accepted (append-only migration log; not split per owner decision, CLAUDE.md rule 6)**
- [ ] `structure/large-file` (medium) backend/src/algo_dashboard/services/deployments.py:0 — 1419 lines (consider splitting)
- [ ] `structure/large-file` (medium) backend/src/algo_dashboard/services/backtest.py:0 — 1104 lines (consider splitting)
- [x] `structure/no-license` (medium) :0 — No LICENSE file found — **false-positive (LICENSE at repo root; scan targets backend/)**
- [x] `structure/no-gitignore` (medium) :0 — No .gitignore found — **false-positive (.gitignore at repo root; scan targets backend/)**
- [x] `structure/no-py-typed` (medium) :0 — Type hints used but no py.typed marker found — **fixed (added backend/src/algo_dashboard/py.typed)**

## complexity (133)

Sorted by cyclomatic complexity (worst first).

- [ ] `radon/CC77` backend/src/algo_dashboard/data/instruments.py:292 — Function 'search' has complexity 77
- [ ] `radon/CC74` backend/src/algo_dashboard/services/backtest.py:215 — Function 'validate_request' has complexity 74
- [ ] `radon/CC72` backend/src/algo_dashboard/execution/risk.py:75 — Function 'approve' has complexity 72
- [ ] `radon/CC71` backend/src/algo_dashboard/backtest/engine.py:290 — Function 'run' has complexity 71
- [x] `radon/CC53` backend/src/algo_dashboard/research/strategy_gate.py:247 — Function 'run_gate' has complexity 53 — **fixed (phased _Gate + check builders; CC 53 → ≤9; full-report snapshot added)**
- [ ] `radon/CC46` backend/src/algo_dashboard/backtest/engine.py:1276 — Function '_apply_fill' has complexity 46
- [ ] `radon/CC46` backend/src/algo_dashboard/services/deployments.py:288 — Function 'create' has complexity 46
- [ ] `radon/CC45` backend/src/algo_dashboard/data/constituents.py:358 — Function 'extract_press_release_changes' has complexity 45
- [ ] `radon/CC45` backend/src/algo_dashboard/services/backtest.py:80 — Function 'normalise_fno' has complexity 45
- [ ] `radon/CC41` backend/src/algo_dashboard/services/research_pipeline.py:78 — Function '_card' has complexity 41
- [ ] `radon/CC40` backend/src/algo_dashboard/cli.py:497 — Function 'cmd_library' has complexity 40
- [ ] `radon/CC38` backend/src/algo_dashboard/services/gate_runner.py:251 — Function 'run_strategy_gate' has complexity 38
- [ ] `radon/CC37` backend/src/algo_dashboard/backtest/metrics.py:172 — Function 'compute_metrics' has complexity 37
- [ ] `radon/CC37` backend/src/algo_dashboard/data/instruments.py:188 — Function 'find_details' has complexity 37
- [ ] `radon/CC37` backend/src/algo_dashboard/services/app_settings.py:90 — Function 'put_settings' has complexity 37
- [ ] `radon/CC37` backend/src/algo_dashboard/services/structures.py:32 — Function 'build_structures' has complexity 37
- [ ] `radon/CC36` backend/src/algo_dashboard/execution/runner.py:431 — Function 'reconcile_startup' has complexity 36
- [ ] `radon/CC36` backend/src/algo_dashboard/execution/runner.py:646 — Function '_run_once_locked' has complexity 36
- [ ] `radon/CC36` backend/src/algo_dashboard/ops/preflight.py:65 — Function 'run_live_preflight' has complexity 36
- [ ] `radon/CC35` backend/src/algo_dashboard/data/quality.py:158 — Function 'analyze_frame_quality' has complexity 35
- [ ] `radon/CC34` backend/src/algo_dashboard/execution/dhan_live.py:238 — Function 'place' has complexity 34
- [ ] `radon/CC33` backend/src/algo_dashboard/data/constituents.py:130 — Function 'build_universe' has complexity 33
- [ ] `radon/CC31` backend/src/algo_dashboard/backtest/engine.py:901 — Function '_enforce_daily_loss_limit' has complexity 31
- [ ] `radon/CC31` backend/src/algo_dashboard/execution/runner.py:1513 — Function '_option_margin' has complexity 31
- [ ] `radon/CC29` backend/src/algo_dashboard/execution/runner.py:1100 — Function '_execute' has complexity 29
- [ ] `radon/CC29` backend/src/algo_dashboard/services/data_sync_config.py:54 — Function 'validate' has complexity 29
- [x] `radon/CC28` backend/src/algo_dashboard/research/signal_eval.py:192 — Function 'evaluate' has complexity 28 — **fixed (helpers + EvalOptions; CC 28 → ≤6; snapshot test added)**
- [ ] `radon/CC28` backend/src/algo_dashboard/backtest/engine.py:1232 — Function '_try_fill' has complexity 28
- [ ] `radon/CC28` backend/src/algo_dashboard/data/expiry_check.py:56 — Function 'expiry_day_report' has complexity 28
- [ ] `radon/CC28` backend/src/algo_dashboard/data/fno_margin_sample.py:132 — Function 'sample_underlying' has complexity 28
- [ ] `radon/CC28` backend/src/algo_dashboard/services/research.py:288 — Function '_run_walk_forward' has complexity 28
- [ ] `radon/CC28` backend/src/algo_dashboard/services/drawdown_breaker.py:71 — Function 'evaluate_trips' has complexity 28
- [ ] `radon/CC27` backend/src/algo_dashboard/data/fno_margin_sample.py:264 — Function 'resolve_margin_rates' has complexity 27
- [ ] `radon/CC27` backend/src/algo_dashboard/data/ban_list.py:20 — Function 'parse_csv' has complexity 27
- [ ] `radon/CC27` backend/src/algo_dashboard/data/fno_backfill.py:205 — Function '_run_backfill' has complexity 27
- [ ] `radon/CC27` backend/src/algo_dashboard/services/drift.py:67 — Function 'compare_sides' has complexity 27
- [ ] `radon/CC27` backend/src/algo_dashboard/services/live.py:43 — Function 'live_checks' has complexity 27
- [ ] `radon/CC26` backend/src/algo_dashboard/jobs.py:103 — Function '_resolve_date_range' has complexity 26
- [ ] `radon/CC26` backend/src/algo_dashboard/services/research.py:84 — Function 'validate_research_request' has complexity 26
- [ ] `radon/CC26` backend/src/algo_dashboard/services/backtest.py:667 — Function 'load_run_inputs' has complexity 26
- [x] `radon/CC25` backend/src/algo_dashboard/research/mdhtml.py:53 — Function 'render' has complexity 25 — **fixed (block parsers; CC 25 → 4; characterization test added)**
- [ ] `radon/CC25` backend/src/algo_dashboard/api_v1/realtime.py:249 — Function 'ws_stream' has complexity 25
- [ ] `radon/CC25` backend/src/algo_dashboard/strategies/fut_trend/strategy.py:95 — Function '_step' has complexity 25
- [ ] `radon/CC25` backend/src/algo_dashboard/backtest/engine.py:1140 — Function '_resolve_group' has complexity 25
- [ ] `radon/CC24` backend/src/algo_dashboard/strategies/_shared/index_option.py:37 — Function 'pick_leg' has complexity 24
- [ ] `radon/CC24` backend/src/algo_dashboard/backtest/engine.py:1076 — Function '_resolve_pending' has complexity 24
- [ ] `radon/CC24` backend/src/algo_dashboard/execution/db_journal.py:107 — Function '_mirror_order' has complexity 24
- [ ] `radon/CC24` backend/src/algo_dashboard/execution/protective_stops.py:65 — Function 'sync_stop' has complexity 24
- [ ] `radon/CC23` backend/src/algo_dashboard/cli.py:415 — Function '_gate_spec_from' has complexity 23
- [x] `radon/CC23` backend/src/algo_dashboard/research/gate_spec.py:96 — Function '_consistent' has complexity 23 — **fixed (equity/fno/override helpers; CC 23 → 6; exact-message tests added)**
- [ ] `radon/CC23` backend/src/algo_dashboard/data/dhan_client.py:123 — Function '_request' has complexity 23
- [ ] `radon/CC23` backend/src/algo_dashboard/services/analytics.py:34 — Function 'run_analytics' has complexity 23
- [ ] `radon/CC22` backend/src/algo_dashboard/strategies/opt_straddle/strategy.py:137 — Function '_manage' has complexity 22
- [ ] `radon/CC22` backend/src/algo_dashboard/strategies/_shared/index_signal_option.py:116 — Function 'on_bar' has complexity 22
- [ ] `radon/CC22` backend/src/algo_dashboard/backtest/engine.py:816 — Function '_service_brackets' has complexity 22
- [ ] `radon/CC22` backend/src/algo_dashboard/backtest/costs.py:96 — Function 'fill_cost_decimal' has complexity 22
- [ ] `radon/CC22` backend/src/algo_dashboard/execution/runner.py:928 — Function '_reconcile_periodic' has complexity 22
- [ ] `radon/CC22` backend/src/algo_dashboard/data/fno_reference.py:309 — Function '_sync_rules' has complexity 22
- [ ] `radon/CC22` backend/src/algo_dashboard/data/dhan_feed.py:209 — Function '_listen' has complexity 22
- [ ] `radon/CC22` backend/src/algo_dashboard/services/coverage.py:261 — Function 'detect_gaps' has complexity 22
- [ ] `radon/CC21` backend/src/algo_dashboard/strategies/_shared/portfolio.py:48 — Function 'capped_weights' has complexity 21
- [ ] `radon/CC21` backend/src/algo_dashboard/strategies/opt_weekly_credit/strategy.py:114 — Function '_enter' has complexity 21
- [ ] `radon/CC21` backend/src/algo_dashboard/strategies/opt_weekly_credit/strategy.py:152 — Function '_manage' has complexity 21
- [ ] `radon/CC21` backend/src/algo_dashboard/backtest/engine.py:1006 — Function '_queue' has complexity 21
- [ ] `radon/CC21` backend/src/algo_dashboard/data/continuous.py:47 — Function 'build_continuous_futures' has complexity 21
- [ ] `radon/CC21` backend/src/algo_dashboard/data/constituents.py:311 — Function '_table_rows' has complexity 21
- [ ] `radon/CC21` backend/src/algo_dashboard/services/ingest.py:44 — Function 'validate_ingest_request' has complexity 21
- [ ] `radon/CC21` backend/src/algo_dashboard/services/promotion.py:172 — Function 'submit_review' has complexity 21
- [x] `radon/CC20` backend/src/algo_dashboard/research/signal_eval.py:304 — Function 'run_signal_test' has complexity 20 — **fixed (overlap/report/config helpers; CC 20 → 11)**
- [ ] `radon/CC20` backend/src/algo_dashboard/strategies/base.py:228 — Function '_day_bounds' has complexity 20
- [ ] `radon/CC20` backend/src/algo_dashboard/strategies/stk_orb/strategy.py:113 — Function 'on_bar' has complexity 20
- [ ] `radon/CC20` backend/src/algo_dashboard/backtest/engine.py:704 — Function '_enforce_expiry' has complexity 20
- [ ] `radon/CC20` backend/src/algo_dashboard/execution/feed.py:111 — Function 'fetch' has complexity 20
- [ ] `radon/CC20` backend/src/algo_dashboard/execution/fno_live.py:189 — Function 'refresh' has complexity 20
- [ ] `radon/CC20` backend/src/algo_dashboard/data/expiry_check.py:104 — Function 'run' has complexity 20
- [ ] `radon/CC20` backend/src/algo_dashboard/data/live_bars.py:106 — Function 'on_packet' has complexity 20
- [ ] `radon/CC20` backend/src/algo_dashboard/services/deployments.py:605 — Function '_monitor' has complexity 20
- [x] `radon/CC20` backend/src/algo_dashboard/services/gate_batch.py:173 — Function 'run_batch' has complexity 20 — **fixed (_precheck_row/_gate_row/_record_done; CC 20 → 12; branch + log tests added)**
- [ ] `radon/CC19` backend/src/algo_dashboard/api.py:53 — Function '_lifespan' has complexity 19
- [x] `radon/CC19` backend/src/algo_dashboard/research/strategy_gate.py:156 — Function 'coverage_precheck' has complexity 19 — **fixed (_scan_probes + _coverage_check)**
- [ ] `radon/CC19` backend/src/algo_dashboard/execution/runner.py:1022 — Function '_service_brackets' has complexity 19
- [ ] `radon/CC19` backend/src/algo_dashboard/execution/runner.py:1493 — Function '_margin_rates' has complexity 19
- [ ] `radon/CC19` backend/src/algo_dashboard/execution/protective_stops.py:194 — Function 'check_escalation' has complexity 19
- [ ] `radon/CC19` backend/src/algo_dashboard/data/option_spreads.py:20 — Function 'chain_rows' has complexity 19
- [ ] `radon/CC19` backend/src/algo_dashboard/services/paper_checks.py:151 — Function '_deployment_checks' has complexity 19
- [ ] `radon/CC19` backend/src/algo_dashboard/services/reports.py:31 — Function 'build_report' has complexity 19
- [ ] `radon/CC18` backend/src/algo_dashboard/strategies/stk_orb/strategy.py:156 — Function '_manage' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/backtest/repro.py:96 — Function 'write_backtest_diagnostic_artifacts' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/backtest/repro.py:149 — Function 'save_backtest_run' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/backtest/engine.py:855 — Function '_enforce_intraday_squareoff' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/execution/killswitch.py:58 — Function 'trigger_layer2' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/execution/email_outbox.py:100 — Function 'flush' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/ops/backup.py:30 — Function 'create_backup' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/data/nse_prices.py:174 — Function 'find_dhan_breaks' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/data/fno_coverage.py:60 — Function 'Probe' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/data/fno_coverage.py:149 — Function '_load' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/data/live_store.py:183 — Function 'official_done' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/data/dhan_probe.py:253 — Function 'rest_session_checks' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/data/nse_archives.py:716 — Function '_violations' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/services/data_sync.py:830 — Function 'status' has complexity 18
- [ ] `radon/CC18` backend/src/algo_dashboard/services/library.py:112 — Function 'data_coverage' has complexity 18
- [x] `radon/CC18` backend/src/algo_dashboard/services/instruments.py:77 — Function 'upsert_instruments' has complexity 18 — **fixed (_instrument_row + _str_or_none/_text_or_none; CC 18 → ≤3; exact-parameter tests added)**
- [x] `radon/CC18` backend/src/algo_dashboard/services/data_health.py:314 — Function 'compute' has complexity 18 — **fixed (_summary + _token_needs_attention; CC 18 → ≤6; summary tests added)**
- [ ] `radon/CC17` backend/src/algo_dashboard/backtest/engine.py:558 — Function '_enforce_max_hold' has complexity 17
- [ ] `radon/CC17` backend/src/algo_dashboard/execution/killswitch.py:25 — Function 'trigger_layer1' has complexity 17
- [ ] `radon/CC17` backend/src/algo_dashboard/execution/runner.py:392 — Function 'warmup' has complexity 17
- [ ] `radon/CC17` backend/src/algo_dashboard/execution/runner.py:740 — Function '_update_daily_bars' has complexity 17
- [ ] `radon/CC17` backend/src/algo_dashboard/execution/runner.py:1237 — Function '_group_precheck' has complexity 17
- [ ] `radon/CC17` backend/src/algo_dashboard/execution/paper.py:45 — Function 'place' has complexity 17
- [ ] `radon/CC17` backend/src/algo_dashboard/data/fno_coverage.py:201 — Function '_resolve' has complexity 17
- [ ] `radon/CC17` backend/src/algo_dashboard/data/fno_coverage.py:72 — Function 'parse' has complexity 17
- [ ] `radon/CC17` backend/src/algo_dashboard/services/data_sync.py:136 — Function 'targets' has complexity 17
- [ ] `radon/CC17` backend/src/algo_dashboard/services/data_sync.py:553 — Function 'run_once' has complexity 17
- [x] `radon/CC17` backend/src/algo_dashboard/services/reconciliation.py:55 — Function 'reconcile' has complexity 17 — **fixed (_position_diffs + _status; CC 17 → ≤8; state tests added)**
- [ ] `radon/CC17` backend/src/algo_dashboard/services/deployments.py:802 — Function 'stream_snapshot' has complexity 17
- [ ] `radon/CC16` backend/src/algo_dashboard/cli.py:627 — Function 'cmd_nse_prices' has complexity 16
- [ ] `radon/CC16` backend/src/algo_dashboard/api_v1/universes.py:36 — Function 'scan_universe' has complexity 16
- [ ] `radon/CC16` backend/src/algo_dashboard/strategies/base.py:78 — Function 'check_capability' has complexity 16
- [ ] `radon/CC16` backend/src/algo_dashboard/strategies/stk_orb/strategy.py:79 — Function '_select' has complexity 16
- [ ] `radon/CC16` backend/src/algo_dashboard/strategies/stk_vwap_rev/strategy.py:136 — Function 'on_bar' has complexity 16
- [ ] `radon/CC16` backend/src/algo_dashboard/strategies/stk_vwap_rev/strategy.py:180 — Function '_manage' has complexity 16
- [ ] `radon/CC16` backend/src/algo_dashboard/backtest/engine.py:621 — Function '_margin_for_fill' has complexity 16
- [ ] `radon/CC16` backend/src/algo_dashboard/backtest/analytics.py:200 — Function 'cost_attribution' has complexity 16
- [ ] `radon/CC16` backend/src/algo_dashboard/execution/runner.py:520 — Function 'run' has complexity 16
- [ ] `radon/CC16` backend/src/algo_dashboard/execution/runner.py:998 — Function '_register_bracket' has complexity 16
- [ ] `radon/CC16` backend/src/algo_dashboard/data/catalog.py:57 — Function 'refresh' has complexity 16
- [ ] `radon/CC16` backend/src/algo_dashboard/data/curate.py:121 — Function 'build' has complexity 16
- [x] `radon/CC16` backend/src/algo_dashboard/services/alerts.py:41 — Function 'put_config' has complexity 16 — **fixed (per-key setters; CC 16 → ≤7; exact-message tests added)**
- [ ] `radon/CC16` backend/src/algo_dashboard/services/data_sync.py:769 — Function 'work_task' has complexity 16
- [x] `radon/CC16` backend/src/algo_dashboard/services/holdout_run.py:146 — Function 'data_gap' has complexity 16 — **fixed (_fno_staleness + _equity_staleness; CC 16 → 4; path tests added)**
- [x] `radon/CC16` backend/src/algo_dashboard/services/broker.py:237 — Function 'ip_status' has complexity 16 — **fixed (_read_ip_items + _whitelisted; CC 16 → 4; branch tests added)**
- [ ] `radon/CC16` backend/src/algo_dashboard/services/backtest.py:937 — Function 'resolve_symbols_from_db' has complexity 16
- [x] `radon/CC16` backend/src/algo_dashboard/services/gate_batch.py:421 — Function 'data_gaps' has complexity 16 — **fixed (_fno_gaps + _equity_gaps; CC 16 → 2; exact-message tests added)**

## zen (99)

### zen/deep-nesting (12)
- [ ] backend/src/algo_dashboard/jobs.py:264 — Function 'submit' has nesting depth 7 (max 5)
- [ ] backend/src/algo_dashboard/jobs.py:313 — Function '_run' has nesting depth 7 (max 5)
- [ ] backend/src/algo_dashboard/strategies/_shared/index_signal_option.py:116 — Function 'on_bar' has nesting depth 6 (max 5)
- [ ] backend/src/algo_dashboard/execution/runner.py:520 — Function 'run' has nesting depth 6 (max 5)
- [ ] backend/src/algo_dashboard/execution/dhan_live.py:238 — Function 'place' has nesting depth 6 (max 5)
- [ ] backend/src/algo_dashboard/execution/fno_live.py:189 — Function 'refresh' has nesting depth 6 (max 5)
- [ ] backend/src/algo_dashboard/db/connection.py:67 — Function 'transaction' has nesting depth 6 (max 5)
- [ ] backend/src/algo_dashboard/data/fno_backfill.py:205 — Function '_run_backfill' has nesting depth 7 (max 5)
- [ ] backend/src/algo_dashboard/data/constituents.py:311 — Function '_table_rows' has nesting depth 6 (max 5)
- [ ] backend/src/algo_dashboard/data/dhan_probe.py:51 — Function 'parse_packets' has nesting depth 7 (max 5)
- [ ] backend/src/algo_dashboard/services/data_sync.py:830 — Function 'status' has nesting depth 7 (max 5)
- [ ] backend/src/algo_dashboard/services/deployments.py:605 — Function '_monitor' has nesting depth 6 (max 5)

### zen/dense-code (35)
- [x] backend/src/algo_dashboard/cli.py:520 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/research/stress.py:14 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/strategies/toolkit.py:28 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/strategies/idx_orb/strategy.py:6 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/strategies/stk_vwap_rev/strategy.py:8 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/strategies/stk_vwap_rev/strategy.py:9 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/strategies/_shared/index_signal_option.py:7 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/strategies/_shared/index_signal_option.py:10 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/strategies/idx_pdhl/strategy.py:6 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/backtest/engine.py:743 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/backtest/costs.py:12 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/backtest/costs.py:30 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/backtest/costs.py:31 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/backtest/costs.py:33 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/backtest/analytics.py:156 — Multiple statements on one line — **fixed (split into three statements)**
- [x] backend/src/algo_dashboard/execution/runner.py:1239 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/execution/alert_email.py:55 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/execution/alert_email.py:62 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/execution/alert_email.py:64 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/execution/alert_email.py:65 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/execution/alert_email.py:66 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/execution/alert_email.py:68 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/execution/alert_email.py:69 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/execution/alert_email.py:70 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/execution/alert_email.py:72 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/data/expiry_check.py:59 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/data/fno_backfill.py:9 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/data/fno_backfill.py:12 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/data/live_store.py:88 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/services/alerts.py:19 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/services/library.py:6 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/services/library.py:114 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/services/holdout_run.py:216 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/services/data_sync_config.py:4 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**
- [x] backend/src/algo_dashboard/services/live_capture.py:4 — Multiple statements on one line — **false-positive (semicolons in docstring/string; rule suppressed, ruff E702 covers code)**

### zen/large-class (6)
- [ ] backend/src/algo_dashboard/backtest/engine.py:199 — Class 'BacktestEngine' has 35 methods (max 20)
- [ ] backend/src/algo_dashboard/execution/runner.py:249 — Class 'TradingLoop' has 47 methods (max 20)
- [ ] backend/src/algo_dashboard/execution/risk.py:53 — Class 'RiskManager' has 21 methods (max 20)
- [ ] backend/src/algo_dashboard/execution/paper_worker.py:106 — Class 'PaperWorker' has 27 methods (max 20)
- [ ] backend/src/algo_dashboard/data/dhan_client.py:93 — Class 'DhanClient' has 34 methods (max 20)
- [ ] backend/src/algo_dashboard/services/deployments.py:112 — Class 'DeploymentService' has 51 methods (max 20)

### zen/long-function (32)
- [ ] backend/src/algo_dashboard/jobs.py:264 — Function 'submit' is 100 lines (max 75)
- [ ] backend/src/algo_dashboard/api.py:53 — Function '_lifespan' is 153 lines (max 75)
- [ ] backend/src/algo_dashboard/cli.py:497 — Function 'cmd_library' is 78 lines (max 75)
- [ ] backend/src/algo_dashboard/cli.py:1359 — Function 'build_parser' is 327 lines (max 75)
- [x] backend/src/algo_dashboard/research/strategy_gate.py:247 — Function 'run_gate' is 124 lines (max 75) — **fixed**
- [ ] backend/src/algo_dashboard/backtest/metrics.py:172 — Function 'compute_metrics' is 151 lines (max 75)
- [ ] backend/src/algo_dashboard/backtest/repro.py:149 — Function 'save_backtest_run' is 76 lines (max 75)
- [ ] backend/src/algo_dashboard/backtest/engine.py:290 — Function 'run' is 199 lines (max 75)
- [ ] backend/src/algo_dashboard/backtest/engine.py:1276 — Function '_apply_fill' is 182 lines (max 75)
- [ ] backend/src/algo_dashboard/backtest/options_model.py:154 — Function 'build_modelled_option_bars' is 85 lines (max 75)
- [ ] backend/src/algo_dashboard/execution/runner.py:431 — Function 'reconcile_startup' is 87 lines (max 75)
- [ ] backend/src/algo_dashboard/execution/runner.py:561 — Function '_handle_tick_error' is 79 lines (max 75)
- [ ] backend/src/algo_dashboard/execution/runner.py:646 — Function '_run_once_locked' is 92 lines (max 75)
- [ ] backend/src/algo_dashboard/execution/runner.py:1100 — Function '_execute' is 103 lines (max 75)
- [ ] backend/src/algo_dashboard/execution/email_outbox.py:100 — Function 'flush' is 86 lines (max 75)
- [ ] backend/src/algo_dashboard/execution/dhan_live.py:238 — Function 'place' is 101 lines (max 75)
- [ ] backend/src/algo_dashboard/execution/risk.py:75 — Function 'approve' is 115 lines (max 75)
- [ ] backend/src/algo_dashboard/execution/protective_stops.py:65 — Function 'sync_stop' is 116 lines (max 75)
- [ ] backend/src/algo_dashboard/ops/preflight.py:65 — Function 'run_live_preflight' is 107 lines (max 75)
- [ ] backend/src/algo_dashboard/data/fno_backfill.py:205 — Function '_run_backfill' is 98 lines (max 75)
- [ ] backend/src/algo_dashboard/data/bars_backfill.py:161 — Function '_run_bars_backfill' is 112 lines (max 75)
- [ ] backend/src/algo_dashboard/data/instruments.py:188 — Function 'find_details' is 80 lines (max 75)
- [ ] backend/src/algo_dashboard/data/instruments.py:292 — Function 'search' is 180 lines (max 75)
- [ ] backend/src/algo_dashboard/data/constituents.py:130 — Function 'build_universe' is 91 lines (max 75)
- [ ] backend/src/algo_dashboard/data/quality.py:158 — Function 'analyze_frame_quality' is 124 lines (max 75)
- [ ] backend/src/algo_dashboard/data/dhan_client.py:123 — Function '_request' is 84 lines (max 75)
- [ ] backend/src/algo_dashboard/data/dhan_client.py:251 — Function 'intraday_minute' is 81 lines (max 75)
- [ ] backend/src/algo_dashboard/services/coverage.py:362 — Function 'quality_findings' is 78 lines (max 75)
- [ ] backend/src/algo_dashboard/services/gate_runner.py:251 — Function 'run_strategy_gate' is 116 lines (max 75)
- [ ] backend/src/algo_dashboard/services/deployments.py:288 — Function 'create' is 115 lines (max 75)
- [ ] backend/src/algo_dashboard/services/structures.py:32 — Function 'build_structures' is 96 lines (max 75)
- [ ] backend/src/algo_dashboard/services/backtest.py:215 — Function 'validate_request' is 177 lines (max 75)

### zen/too-many-params (14)
- [x] backend/src/algo_dashboard/research/signal_eval.py:192 — Function 'evaluate' has 13 parameters (max 10) — **fixed (EvalOptions groups the tuning args; 9 params)**
- [x] backend/src/algo_dashboard/research/signal_eval.py:304 — Function 'run_signal_test' has 12 parameters (max 10) — **fixed (SignalTestContext groups ledger/register/holdout/reports_dir; ledger config hash unchanged)**
- [x] backend/src/algo_dashboard/research/strategy_gate.py:247 — Function 'run_gate' has 17 parameters (max 10) — **fixed (GateConfig; 7 params)**
- [ ] backend/src/algo_dashboard/backtest/repro.py:149 — Function 'save_backtest_run' has 18 parameters (max 10)
- [ ] backend/src/algo_dashboard/execution/dhan_live.py:94 — Function 'place_super_order' has 11 parameters (max 10)
- [ ] backend/src/algo_dashboard/db/repository.py:247 — Function 'record_backtest_run' has 15 parameters (max 10)
- [ ] backend/src/algo_dashboard/data/fno_backfill.py:195 — Function 'run_backfill' has 13 parameters (max 10)
- [ ] backend/src/algo_dashboard/data/fno_backfill.py:205 — Function '_run_backfill' has 13 parameters (max 10)
- [ ] backend/src/algo_dashboard/data/bars_backfill.py:149 — Function 'run_bars_backfill' has 11 parameters (max 10)
- [ ] backend/src/algo_dashboard/data/bars_backfill.py:161 — Function '_run_bars_backfill' has 11 parameters (max 10)
- [ ] backend/src/algo_dashboard/data/fno_data.py:152 — Function 'option_contracts' has 11 parameters (max 10)
- [ ] backend/src/algo_dashboard/data/dhan_client.py:376 — Function 'rolling_option' has 11 parameters (max 10)
- [x] backend/src/algo_dashboard/services/orders.py:65 — Function 'list_orders' has 11 parameters (max 10) — **fixed (OrderFilter; 11 → 4 params; filter/paging tests added)**
- [ ] backend/src/algo_dashboard/services/backtest.py:869 — Function '_run_engine' has 13 parameters (max 10)


## lint (0)

No findings.

## imports (0)

No findings.
