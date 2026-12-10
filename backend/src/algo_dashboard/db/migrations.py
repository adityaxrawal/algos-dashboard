"""Versioned SQLite schema migrations."""

from __future__ import annotations

import json
import sqlite3
import threading

from ..clock import utc_iso

_MIGRATION_LOCK = threading.Lock()

MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "initial_core_schema",
        """
        CREATE TABLE IF NOT EXISTS configs (
            config_id TEXT PRIMARY KEY,
            strategy TEXT NOT NULL,
            version INTEGER NOT NULL,
            schema_version INTEGER NOT NULL DEFAULT 1,
            config_json TEXT NOT NULL,
            config_hash TEXT NOT NULL,
            parent_id TEXT,
            created_at TEXT NOT NULL,
            archived_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_configs_strategy_ver ON configs(strategy, version);

        CREATE TABLE IF NOT EXISTS backtest_runs (
            run_id TEXT PRIMARY KEY,
            strategy TEXT NOT NULL,
            config_id TEXT,
            config_hash TEXT NOT NULL,
            code_git_hash TEXT NOT NULL,
            data_version_hash TEXT NOT NULL,
            is_synthetic INTEGER NOT NULL DEFAULT 0,
            date_from TEXT NOT NULL,
            date_to TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            status TEXT NOT NULL,
            metrics_json TEXT,
            gate_passed INTEGER,
            gate_reasons_json TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_backtest_runs_strategy ON backtest_runs(strategy, created_at);

        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY,
            mode TEXT NOT NULL CHECK(mode IN ('paper', 'live')),
            strategy TEXT NOT NULL,
            config_id TEXT,
            config_hash TEXT NOT NULL,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL,
            ended_at TEXT,
            processed_bar_watermark TEXT,
            strategy_state_json TEXT,
            pid INTEGER
        );

        CREATE TABLE IF NOT EXISTS run_locks (
            lock_key TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            pid INTEGER NOT NULL,
            acquired_at TEXT NOT NULL,
            heartbeat_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS commands (
            command_id TEXT PRIMARY KEY,
            idempotency_key TEXT NOT NULL UNIQUE,
            run_id TEXT,
            action TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('PENDING', 'PROCESSING', 'DONE', 'FAILED')),
            result_json TEXT,
            created_at TEXT NOT NULL,
            processed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_commands_status ON commands(status, created_at);

        CREATE TABLE IF NOT EXISTS orders (
            order_uid TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            correlation_id TEXT NOT NULL UNIQUE,
            broker_order_id TEXT,
            parent_order_uid TEXT,
            symbol TEXT NOT NULL,
            security_id TEXT NOT NULL,
            segment TEXT NOT NULL,
            side TEXT NOT NULL,
            order_type TEXT NOT NULL,
            product TEXT NOT NULL,
            qty INTEGER NOT NULL,
            filled_qty INTEGER NOT NULL DEFAULT 0,
            remaining_qty INTEGER NOT NULL,
            price REAL NOT NULL DEFAULT 0.0,
            trigger_price REAL NOT NULL DEFAULT 0.0,
            state TEXT NOT NULL,
            reject_reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_orders_run ON orders(run_id, state);
        CREATE INDEX IF NOT EXISTS idx_orders_broker_id ON orders(broker_order_id);

        CREATE TABLE IF NOT EXISTS order_transitions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_uid TEXT NOT NULL,
            from_state TEXT,
            to_state TEXT NOT NULL,
            reason TEXT,
            ts_utc TEXT NOT NULL,
            FOREIGN KEY(order_uid) REFERENCES orders(order_uid)
        );

        CREATE TABLE IF NOT EXISTS fills (
            fill_id TEXT PRIMARY KEY,
            order_uid TEXT NOT NULL,
            run_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            qty INTEGER NOT NULL,
            price REAL NOT NULL,
            costs_json TEXT NOT NULL,
            broker_trade_id TEXT,
            ts_utc TEXT NOT NULL,
            FOREIGN KEY(order_uid) REFERENCES orders(order_uid)
        );
        CREATE INDEX IF NOT EXISTS idx_fills_run ON fills(run_id, ts_utc);

        CREATE TABLE IF NOT EXISTS positions (
            run_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            security_id TEXT NOT NULL,
            product TEXT NOT NULL,
            qty INTEGER NOT NULL,
            avg_price REAL NOT NULL,
            realized_pnl REAL NOT NULL DEFAULT 0.0,
            opened_at TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (run_id, symbol)
        );

        CREATE TABLE IF NOT EXISTS trades (
            trade_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            qty INTEGER NOT NULL,
            entry_price REAL NOT NULL,
            exit_price REAL NOT NULL,
            entry_ts TEXT NOT NULL,
            exit_ts TEXT NOT NULL,
            gross_pnl REAL NOT NULL,
            costs REAL NOT NULL,
            net_pnl REAL NOT NULL,
            branch TEXT,
            tag TEXT,
            reason TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_trades_run ON trades(run_id, exit_ts);

        CREATE TABLE IF NOT EXISTS events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT,
            event_type TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'info',
            payload_json TEXT NOT NULL,
            ts_utc TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, event_id);

        CREATE TABLE IF NOT EXISTS alerts_outbox (
            alert_id TEXT PRIMARY KEY,
            dedupe_key TEXT,
            severity TEXT NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('PENDING', 'SENT', 'FAILED')),
            attempts INTEGER NOT NULL DEFAULT 0,
            next_retry_at TEXT,
            last_error TEXT,
            created_at TEXT NOT NULL,
            sent_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_alerts_status ON alerts_outbox(status, next_retry_at);

        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            details_json TEXT NOT NULL,
            ts_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS jobs (
            job_id TEXT PRIMARY KEY,
            job_type TEXT NOT NULL,
            status TEXT NOT NULL,
            progress_pct REAL NOT NULL DEFAULT 0.0,
            params_json TEXT NOT NULL,
            result_json TEXT,
            error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """,
    ),
    (
        2,
        "strip_strategy_artifacts",
        """
        DELETE FROM backtest_runs;
        DROP TABLE IF EXISTS configs;
        """,
    ),
    (
        3,
        "m1_data_layer",
        """
        CREATE TABLE IF NOT EXISTS instruments (
            instrument_id TEXT PRIMARY KEY,
            symbol TEXT NOT NULL,
            name TEXT,
            segment TEXT NOT NULL,
            instrument_type TEXT NOT NULL,
            security_id TEXT,
            lot_size INTEGER,
            tick_size NUMERIC,
            expiry TEXT,
            strike NUMERIC,
            option_type TEXT,
            underlying TEXT,
            margin_pct NUMERIC,
            valid_from TEXT,
            valid_to TEXT,
            master_synced_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_instruments_symbol_seg ON instruments(symbol, segment);
        CREATE INDEX IF NOT EXISTS idx_instruments_seg_type ON instruments(segment, instrument_type);
        CREATE INDEX IF NOT EXISTS idx_instruments_security ON instruments(security_id);
        CREATE TABLE IF NOT EXISTS candle_coverage (
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            first_ts TEXT,
            last_ts TEXT,
            bar_count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (symbol, timeframe)
        );
        ALTER TABLE jobs ADD COLUMN dedupe_key TEXT;
        ALTER TABLE jobs ADD COLUMN ingest_fingerprint TEXT;
        CREATE UNIQUE INDEX IF NOT EXISTS uq_jobs_active_ingest
            ON jobs(ingest_fingerprint)
            WHERE ingest_fingerprint IS NOT NULL AND status IN ('queued', 'running');
        """,
    ),
    (
        4,
        "instruments_add_kind",
        """
        ALTER TABLE instruments ADD COLUMN kind TEXT NOT NULL DEFAULT 'contract';
        """,
    ),
    (
        5,
        "watchlists",
        """
        CREATE TABLE IF NOT EXISTS watchlists (
            watchlist_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS uq_watchlists_name ON watchlists(name);
        CREATE TABLE IF NOT EXISTS watchlist_items (
            watchlist_id TEXT NOT NULL,
            instrument_id TEXT NOT NULL,
            position INTEGER NOT NULL DEFAULT 0,
            added_at TEXT NOT NULL,
            PRIMARY KEY (watchlist_id, instrument_id)
        );
        CREATE INDEX IF NOT EXISTS idx_watchlist_items_order
            ON watchlist_items(watchlist_id, position);
        """,
    ),
    (
        6,
        "settings_kv",
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            updated_by TEXT
        );
        """,
    ),
    (
        7,
        "deployments",
        """
        CREATE TABLE IF NOT EXISTS deployments (
            deployment_id TEXT PRIMARY KEY,
            strategy_id TEXT NOT NULL,
            mode TEXT NOT NULL CHECK(mode IN ('paper', 'live')),
            state TEXT NOT NULL CHECK(state IN (
                'created', 'preflight', 'running', 'pausing', 'paused',
                'stopping', 'stopped', 'errored', 'failed'
            )),
            config_json TEXT NOT NULL,
            params_json TEXT NOT NULL,
            capital TEXT NOT NULL,
            created_at TEXT NOT NULL,
            started_at TEXT,
            stopped_at TEXT,
            last_heartbeat_at TEXT,
            updated_at TEXT NOT NULL,
            error TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_deployments_created ON deployments(created_at, deployment_id);
        CREATE UNIQUE INDEX IF NOT EXISTS uq_deployments_active
            ON deployments(strategy_id, mode)
            WHERE state IN ('preflight', 'running', 'pausing', 'paused', 'stopping');

        CREATE TABLE IF NOT EXISTS kill_switch_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            layer INTEGER NOT NULL CHECK(layer IN (1, 2, 3)),
            action TEXT NOT NULL CHECK(action IN ('engage', 'release')),
            reason TEXT NOT NULL,
            actor TEXT NOT NULL,
            ts_utc TEXT NOT NULL,
            deployment_id TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_kill_switch_events_ts ON kill_switch_events(ts_utc DESC);

        CREATE TABLE IF NOT EXISTS risk_limits (
            scope TEXT NOT NULL CHECK(scope IN ('global', 'deployment')),
            scope_id TEXT NOT NULL DEFAULT '',
            max_daily_loss TEXT,
            max_open_positions INTEGER,
            max_orders_per_day INTEGER,
            max_position_value TEXT,
            updated_at TEXT NOT NULL,
            updated_by TEXT,
            PRIMARY KEY (scope, scope_id)
        );

        CREATE TABLE IF NOT EXISTS idempotency_keys (
            key TEXT NOT NULL,
            route TEXT NOT NULL,
            request_hash TEXT NOT NULL,
            status_code INTEGER NOT NULL,
            response_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (key, route)
        );
        """,
    ),
    (
        8,
        "deployment_pnl_logs",
        """
        CREATE TABLE IF NOT EXISTS deployment_pnl (
            deployment_id TEXT NOT NULL,
            ts TEXT NOT NULL,
            realized TEXT NOT NULL,
            unrealized TEXT NOT NULL,
            equity TEXT NOT NULL,
            PRIMARY KEY (deployment_id, ts)
        );

        CREATE TABLE IF NOT EXISTS deployment_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            deployment_id TEXT NOT NULL,
            ts TEXT NOT NULL,
            level TEXT NOT NULL,
            message TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_deployment_logs_dep ON deployment_logs(deployment_id, id);
        """,
    ),
    (
        9,
        "strategy_presets",
        """
        CREATE TABLE IF NOT EXISTS strategy_presets (
            preset_id TEXT PRIMARY KEY,
            strategy_id TEXT NOT NULL,
            name TEXT NOT NULL,
            params_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS uq_strategy_presets_name
            ON strategy_presets(strategy_id, lower(name));
        """,
    ),
    (
        10,
        "live_gates",
        """
        CREATE TABLE IF NOT EXISTS live_confirmations (
            token_hash TEXT PRIMARY KEY,
            deployment_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used_at TEXT,
            actor TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS paper_sessions (
            strategy_id TEXT NOT NULL,
            session_date TEXT NOT NULL,
            deployment_id TEXT NOT NULL,
            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            errored INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (strategy_id, session_date, deployment_id)
        );

        CREATE TABLE IF NOT EXISTS promotion_reviews (
            review_id TEXT PRIMARY KEY,
            strategy_id TEXT NOT NULL,
            decision TEXT NOT NULL CHECK(decision IN ('approve', 'reject')),
            reviewer TEXT NOT NULL,
            notes TEXT NOT NULL,
            sessions_counted INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_promotion_reviews_strategy ON promotion_reviews(strategy_id, created_at);
        """,
    ),
    (
        11,
        "corporate_actions",
        """
        CREATE TABLE IF NOT EXISTS corporate_actions (
            id TEXT PRIMARY KEY,
            symbol TEXT NOT NULL,
            ex_date TEXT NOT NULL,
            kind TEXT NOT NULL,
            factor REAL NOT NULL,
            note TEXT,
            source TEXT NOT NULL DEFAULT 'manual',
            created_at TEXT NOT NULL,
            UNIQUE (symbol, ex_date, kind)
        );
        CREATE INDEX IF NOT EXISTS idx_corporate_actions_symbol ON corporate_actions(symbol, ex_date);
        """,
    ),
    (
        12,
        "fno_reference",
        """
        CREATE TABLE IF NOT EXISTS lot_sizes (
            symbol TEXT NOT NULL,
            effective_from TEXT NOT NULL,
            lot_size INTEGER NOT NULL,
            verified INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'manual',
            note TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (symbol, effective_from)
        );
        CREATE TABLE IF NOT EXISTS expiry_rules (
            underlying TEXT NOT NULL,
            kind TEXT NOT NULL,
            effective_from TEXT NOT NULL,
            weekday INTEGER NOT NULL,
            verified INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'manual',
            PRIMARY KEY (underlying, kind, effective_from)
        );
        INSERT OR IGNORE INTO lot_sizes (symbol, effective_from, lot_size, verified, source, note) VALUES
            ('NIFTY', '2000-01-01', 65, 0, 'seed', 'current value from the repo instrument constants - applied to ALL dates until you add history'),
            ('BANKNIFTY', '2000-01-01', 30, 0, 'seed', 'current value from the repo instrument constants - applied to ALL dates until you add history'),
            ('FINNIFTY', '2000-01-01', 60, 0, 'seed', 'current value from the repo instrument constants - applied to ALL dates until you add history'),
            ('MIDCPNIFTY', '2000-01-01', 120, 0, 'seed', 'current value from the repo instrument constants - applied to ALL dates until you add history');
        INSERT OR IGNORE INTO expiry_rules (underlying, kind, effective_from, weekday, verified, source) VALUES
            ('NIFTY', 'weekly', '2000-01-01', 3, 0, 'seed from memory - verify against NSE circulars'),
            ('NIFTY', 'weekly', '2025-09-01', 1, 0, 'seed from memory - verify against NSE circulars'),
            ('*', 'monthly', '2000-01-01', 3, 0, 'seed from memory - last Thursday, verify'),
            ('*', 'monthly', '2025-09-01', 1, 0, 'seed from memory - last Tuesday, verify');
        """,
    ),
    (
        13,
        "portfolio_limits",
        """
        ALTER TABLE risk_limits ADD COLUMN max_total_capital TEXT;
        ALTER TABLE risk_limits ADD COLUMN max_symbol_concentration_pct TEXT;
        """,
    ),
    (
        14,
        "data_series",
        """
        CREATE TABLE IF NOT EXISTS data_series (
            name TEXT NOT NULL,
            date TEXT NOT NULL,
            value REAL NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (name, date)
        );
        """,
    ),
    (
        15,
        "drop_data_series",
        """
        DROP TABLE IF EXISTS data_series;
        """,
    ),
    (
        16,
        "nse_ingests",
        """
        CREATE TABLE IF NOT EXISTS nse_ingests (
            dataset TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('ok', 'no_session', 'not_published', 'error')),
            rows INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT NOT NULL DEFAULT '',
            raw_path TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '',
            fetched_at TEXT NOT NULL,
            PRIMARY KEY (dataset, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_nse_ingests_status ON nse_ingests(dataset, status, trade_date);
        """,
    ),
    (
        17,
        "signal_versions",
        """
        CREATE TABLE IF NOT EXISTS signal_versions (
            signal_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            code_hash TEXT NOT NULL,
            params_json TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            rows INTEGER NOT NULL DEFAULT 0,
            first_date TEXT,
            last_date TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (signal_id, version)
        );
        """,
    ),
    (
        18,
        "verified_index_fno_reference",
        # M19: NIFTY / BANKNIFTY lot sizes (keyed by first expiry) from NSE circulars and F&O bhavcopies, and expiry rules
        # checked against every settled expiry Dec 2021 - Dec 2026. Never overwrites a row someone already verified.
        """
        INSERT INTO lot_sizes (symbol, effective_from, lot_size, verified, source, note) VALUES
            ('NIFTY', '2021-04-01', 75, 1, 'NSE/FAOP/47854', 'present lot 75 (circular 31 Mar 2021), contracts expiring before 29 Jul 2021'),
            ('NIFTY', '2021-07-29', 50, 1, 'NSE/FAOP/47854', 'July 2021 monthly on, Aug 2021 weeklies on (July weeklies kept 75), bhavcopy-derived 50 Dec 2021-Apr 2024'),
            ('NIFTY', '2024-04-26', 25, 1, 'NSE/FAOP/61415', 'every contract after the 25 Apr 2024 expiry, first weekly 2 May 2024'),
            ('NIFTY', '2024-12-27', 75, 1, 'NSE/FAOP/64625 + nse-bhavcopy', 'last 25-lot weekly 19 Dec 2024, monthly 26 Dec 2024 kept 25, first 75-lot weekly 2 Jan 2025'),
            ('NIFTY', '2025-01-30', 25, 1, 'NSE/FAOP/64625 + nse-bhavcopy', 'the 30 Jan 2025 monthly kept the old lot (25) to expiry'),
            ('NIFTY', '2025-01-31', 75, 1, 'NSE/FAOP/64625 + nse-bhavcopy', 'first 75-lot monthly 27 Feb 2025'),
            ('NIFTY', '2025-12-31', 65, 1, 'nse-bhavcopy', 'UDiFF NewBrdLotQty: 30 Dec 2025 last at 75, 6 Jan 2026 first at 65'),
            ('BANKNIFTY', '2021-04-01', 25, 1, 'NSE/FAOP/47854', 'present lot 25, unchanged (circular 31 Mar 2021)'),
            ('BANKNIFTY', '2023-07-27', 15, 1, 'NSE/FAOP/56233', 'July 2023 monthly on, Aug 2023 weeklies on (July weeklies kept 25)'),
            ('BANKNIFTY', '2025-01-30', 30, 1, 'NSE/FAOP/64625 + nse-bhavcopy', '29 Jan 2025 monthly last at 15, 26 Feb 2025 first at 30'),
            ('BANKNIFTY', '2025-06-27', 35, 1, 'nse-bhavcopy', 'UDiFF NewBrdLotQty: 26 Jun 2025 last at 30, 31 Jul 2025 first at 35'),
            ('BANKNIFTY', '2025-12-31', 30, 1, 'nse-bhavcopy', 'UDiFF NewBrdLotQty: 30 Dec 2025 last at 35, 27 Jan 2026 first at 30')
        ON CONFLICT(symbol, effective_from) DO UPDATE SET lot_size=excluded.lot_size, verified=1, source=excluded.source,
            note=excluded.note WHERE lot_sizes.verified = 0;
        INSERT INTO expiry_rules (underlying, kind, effective_from, weekday, verified, source) VALUES
            ('NIFTY', 'weekly', '2021-12-01', 3, 1, 'nse-bhavcopy settled expiries 2021-12..2026-12'),
            ('NIFTY', 'weekly', '2025-09-01', 1, 1, 'nse-bhavcopy settled expiries 2021-12..2026-12'),
            ('NIFTY', 'monthly', '2000-01-01', 3, 0, 'unchecked before Dec 2021'),
            ('NIFTY', 'monthly', '2021-12-01', 3, 1, 'nse-bhavcopy settled expiries 2021-12..2026-12'),
            ('NIFTY', 'monthly', '2025-09-01', 1, 1, 'nse-bhavcopy settled expiries 2021-12..2026-12'),
            ('BANKNIFTY', 'weekly', '2000-01-01', 3, 0, 'unchecked before Dec 2021'),
            ('BANKNIFTY', 'weekly', '2021-12-01', 3, 1, 'nse-bhavcopy settled expiries 2021-12..2026-12'),
            ('BANKNIFTY', 'weekly', '2023-09-01', 2, 1, 'nse-bhavcopy settled expiries 2021-12..2026-12'),
            ('BANKNIFTY', 'weekly', '2024-11-14', -1, 1, 'nse-bhavcopy settled expiries 2021-12..2026-12 (last weekly 13 Nov 2024)'),
            ('BANKNIFTY', 'monthly', '2000-01-01', 3, 0, 'unchecked before Dec 2021'),
            ('BANKNIFTY', 'monthly', '2021-12-01', 3, 1, 'nse-bhavcopy settled expiries 2021-12..2026-12'),
            ('BANKNIFTY', 'monthly', '2024-03-01', 2, 1, 'nse-bhavcopy settled expiries 2021-12..2026-12'),
            ('BANKNIFTY', 'monthly', '2025-01-01', 3, 1, 'nse-bhavcopy settled expiries 2021-12..2026-12'),
            ('BANKNIFTY', 'monthly', '2025-09-01', 1, 1, 'nse-bhavcopy settled expiries 2021-12..2026-12')
        ON CONFLICT(underlying, kind, effective_from) DO UPDATE SET weekday=excluded.weekday, verified=excluded.verified,
            source=excluded.source WHERE expiry_rules.verified = 0;
        """,
    ),
    (
        19,
        "banknifty_jan2025_lot_step",
        # The Jan 2025 BANKNIFTY monthly expired on Thu 30 Jan (monthlies moved to Thursday), not 29 Jan as NSE/FAOP/64625's
        # annexure listed, and kept the 15 lot (bhavcopy of 30 Jan 2025): the 30-lot step starts 31 Jan, not 30 Jan.
        """
        DELETE FROM lot_sizes WHERE symbol = 'BANKNIFTY' AND effective_from = '2025-01-30' AND lot_size = 30
            AND source = 'NSE/FAOP/64625 + nse-bhavcopy';
        INSERT INTO lot_sizes (symbol, effective_from, lot_size, verified, source, note) VALUES
            ('BANKNIFTY', '2025-01-31', 30, 1, 'NSE/FAOP/64625 + nse-bhavcopy', 'Jan 2025 monthly (expired Thu 30 Jan) last at 15, 26 Feb 2025 first at 30')
        ON CONFLICT(symbol, effective_from) DO UPDATE SET lot_size=excluded.lot_size, verified=1, source=excluded.source,
            note=excluded.note WHERE lot_sizes.verified = 0;
        """,
    ),
    (
        20,
        "positions_ltp_and_leg_group",
        """
        ALTER TABLE orders ADD COLUMN leg_group_id TEXT;
        ALTER TABLE positions ADD COLUMN leg_group_id TEXT;
        ALTER TABLE positions ADD COLUMN ltp REAL;
        ALTER TABLE positions ADD COLUMN ltp_ts TEXT;
        ALTER TABLE positions ADD COLUMN spot REAL;
        """,
    ),
    (
        21,
        "deployments_source_run_and_config_hash",
        """
        ALTER TABLE deployments ADD COLUMN source_run_id TEXT;
        ALTER TABLE deployments ADD COLUMN config_hash TEXT;
        """,
    ),
    (
        22,
        "drawdown_breakers",
        """
        CREATE TABLE IF NOT EXISTS drawdown_breakers (
            scope TEXT PRIMARY KEY,
            peak_equity REAL NOT NULL DEFAULT 0.0,
            peak_date TEXT,
            current_equity REAL NOT NULL DEFAULT 0.0,
            drawdown_pct REAL NOT NULL DEFAULT 0.0,
            limit_pct REAL NOT NULL,
            tripped INTEGER NOT NULL DEFAULT 0,
            tripped_at TEXT,
            released_at TEXT,
            release_reason TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS drawdown_breaker_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope TEXT NOT NULL,
            action TEXT NOT NULL,
            drawdown_pct REAL NOT NULL,
            reason TEXT,
            actor TEXT NOT NULL,
            ts_utc TEXT NOT NULL
        );
        """,
    ),
    (
        23,
        "uq_deployments_active_include_errored",
        """
        DROP INDEX IF EXISTS uq_deployments_active;
        CREATE UNIQUE INDEX IF NOT EXISTS uq_deployments_active
            ON deployments(strategy_id, mode)
            WHERE state IN ('preflight', 'running', 'pausing', 'paused', 'stopping', 'errored');
        """,
    ),
    (
        24,
        "margin_sheet_tables",
        # M26.2: Dhan's margin sheet per import day. Leverage values are decimal strings; NULL = not allowed.
        """
        CREATE TABLE IF NOT EXISTS equity_leverage (
            snapshot_date TEXT NOT NULL,
            symbol TEXT NOT NULL,
            isin TEXT NOT NULL,
            intraday TEXT,
            mtf TEXT,
            t5 TEXT,
            PRIMARY KEY (snapshot_date, symbol)
        );
        CREATE INDEX IF NOT EXISTS ix_equity_leverage_isin ON equity_leverage(isin, snapshot_date);
        CREATE TABLE IF NOT EXISTS surveillance (
            snapshot_date TEXT NOT NULL,
            exchange TEXT NOT NULL,
            list TEXT NOT NULL,
            symbol TEXT NOT NULL,
            isin TEXT NOT NULL DEFAULT '',
            stage TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (snapshot_date, exchange, list, symbol)
        );
        CREATE INDEX IF NOT EXISTS ix_surveillance_isin ON surveillance(isin, snapshot_date);
        """,
    ),
    (
        25,
        "equity_leverage_keyed_by_isin",
        # M26.2: the real sheet lists different companies under one symbol (RAJPUTANA, SEL, ZEAL: two ISINs each), so
        # v24's (snapshot_date, symbol) key cannot hold it. Rows are re-imported from the dated files; none can exist yet.
        """
        DROP TABLE IF EXISTS equity_leverage;
        CREATE TABLE equity_leverage (
            snapshot_date TEXT NOT NULL,
            symbol TEXT NOT NULL,
            isin TEXT NOT NULL,
            intraday TEXT,
            mtf TEXT,
            t5 TEXT,
            PRIMARY KEY (snapshot_date, isin)
        );
        CREATE INDEX IF NOT EXISTS ix_equity_leverage_symbol ON equity_leverage(symbol, snapshot_date);
        """,
    ),
    (
        26,
        "equity_leverage_keyed_by_symbol_and_isin",
        # M26.2: ISINs repeat too (SKP / SKP$, FOCUS / FOCUS$, two symbols of one gilt), so neither column alone is a key.
        # The table holds no rows yet (each import failed on v24/v25's key); they come back from the dated files.
        """
        DROP TABLE IF EXISTS equity_leverage;
        CREATE TABLE equity_leverage (
            snapshot_date TEXT NOT NULL,
            symbol TEXT NOT NULL,
            isin TEXT NOT NULL,
            intraday TEXT,
            mtf TEXT,
            t5 TEXT,
            PRIMARY KEY (snapshot_date, symbol, isin)
        );
        CREATE INDEX IF NOT EXISTS ix_equity_leverage_symbol ON equity_leverage(symbol, snapshot_date);
        CREATE INDEX IF NOT EXISTS ix_equity_leverage_isin ON equity_leverage(isin, snapshot_date);
        """,
    ),
    (
        27,
        "gate_batches_and_runs",
        # M29.1: a batch of §6.2 gate runs (one job) and one row per strategy x underlying it gates. The ledger and the
        # report file stay the record of the research; these rows drive the job, the API and the library screen.
        """
        CREATE TABLE IF NOT EXISTS gate_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            requested_by TEXT NOT NULL,
            strategy_ids TEXT NOT NULL,
            settings_json TEXT NOT NULL,
            settings_hash TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'done', 'failed', 'cancelling', 'cancelled')),
            job_id TEXT,
            finished_at TEXT,
            error TEXT
        );
        CREATE TABLE IF NOT EXISTS gate_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL REFERENCES gate_batches(id),
            strategy_id TEXT NOT NULL,
            prereg TEXT NOT NULL,
            underlying TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'done', 'refused', 'failed', 'cancelled')),
            verdict TEXT,
            checks TEXT,
            metrics TEXT,
            prereg_hash TEXT,
            plugin_version TEXT,
            data_hash TEXT,
            git_commit TEXT,
            report_path TEXT,
            started_at TEXT,
            finished_at TEXT,
            error TEXT,
            UNIQUE (batch_id, strategy_id, underlying)
        );
        CREATE INDEX IF NOT EXISTS ix_gate_runs_strategy ON gate_runs(strategy_id, underlying, finished_at);
        """,
    ),
    (
        28,
        "uq_deployments_active_per_config",
        # M31.3/M31.4 (owner 2026-12-09): one active deployment per (strategy, mode, config hash), so the gated paper
        # deployments of a strategy's underlyings — each its own §6.2 config hash — run side by side. Two active copies of
        # one config, or two without a hash (hand-made in F1), still cannot. Wider than v23's index: no repair needed.
        """
        DROP INDEX IF EXISTS uq_deployments_active;
        CREATE UNIQUE INDEX IF NOT EXISTS uq_deployments_active
            ON deployments(strategy_id, mode, COALESCE(config_hash, ''))
            WHERE state IN ('preflight', 'running', 'pausing', 'paused', 'stopping', 'errored');
        """,
    ),
    (
        29,
        "series_catalog_and_sync_queue",
        # M32.6: the series catalog replaces the stale `candle_coverage` (kept, no longer written). Keyed by the Dhan
        # security id + timeframe, so a rename updates `symbol` without losing history; `generation` bumps on every
        # curated rewrite; file stat columns let a refresh skip unchanged files. `sync_tasks` is the durable queue of
        # M32.13 (one task per series and window end, leased), `sync_runs` one row per planner/worker run.
        """
        CREATE TABLE IF NOT EXISTS bar_series (
            security_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            segment TEXT NOT NULL DEFAULT 'NSE_EQ',
            tf TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'dhan',
            first_ts TEXT,
            last_official_ts TEXT,
            bars INTEGER NOT NULL DEFAULT 0,
            generation INTEGER NOT NULL DEFAULT 0,
            content_hash TEXT,
            file_mtime_ns INTEGER,
            file_size INTEGER,
            last_checked_at TEXT,
            state TEXT NOT NULL DEFAULT 'ok',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (security_id, tf)
        );
        CREATE INDEX IF NOT EXISTS ix_bar_series_symbol ON bar_series(symbol, tf);
        CREATE TABLE IF NOT EXISTS sync_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            security_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            segment TEXT NOT NULL,
            tf TEXT NOT NULL,
            window_start TEXT NOT NULL,
            window_end TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'increment' CHECK (kind IN ('increment', 'rebase', 'backfill')),
            priority INTEGER NOT NULL DEFAULT 100,
            state TEXT NOT NULL DEFAULT 'queued'
                CHECK (state IN ('queued', 'leased', 'done', 'failed', 'waiting_token', 'cancelled')),
            attempts INTEGER NOT NULL DEFAULT 0,
            lease_owner TEXT,
            lease_expires_at TEXT,
            last_error TEXT,
            run_id INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (security_id, tf, window_end)
        );
        CREATE INDEX IF NOT EXISTS ix_sync_tasks_state ON sync_tasks(state, priority, id);
        CREATE TABLE IF NOT EXISTS sync_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trigger TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            planned INTEGER NOT NULL DEFAULT 0,
            done INTEGER NOT NULL DEFAULT 0,
            failed INTEGER NOT NULL DEFAULT 0,
            requests INTEGER NOT NULL DEFAULT 0,
            state TEXT NOT NULL DEFAULT 'running',
            note TEXT
        );
        """,
    ),
    (
        30,
        "money_as_decimal_strings",
        # M32.8 (owner 2026-12-09): every REAL column of the trading tables becomes TEXT holding a decimal string
        # (`_money_text`, registered by the pre-step, = str(Decimal(repr(x)))), by the SQLite table-rebuild procedure;
        # the runner turns foreign keys off for this migration and checks them before COMMIT. Column order, defaults,
        # indexes and the fills/order_transitions -> orders references are kept.
        """
        CREATE TABLE orders_v30 (
            order_uid TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            correlation_id TEXT NOT NULL UNIQUE,
            broker_order_id TEXT,
            parent_order_uid TEXT,
            symbol TEXT NOT NULL,
            security_id TEXT NOT NULL,
            segment TEXT NOT NULL,
            side TEXT NOT NULL,
            order_type TEXT NOT NULL,
            product TEXT NOT NULL,
            qty INTEGER NOT NULL,
            filled_qty INTEGER NOT NULL DEFAULT 0,
            remaining_qty INTEGER NOT NULL,
            price TEXT NOT NULL DEFAULT '0',
            trigger_price TEXT NOT NULL DEFAULT '0',
            state TEXT NOT NULL,
            reject_reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            leg_group_id TEXT
        );
        INSERT INTO orders_v30 (order_uid, run_id, correlation_id, broker_order_id, parent_order_uid, symbol, security_id,
            segment, side, order_type, product, qty, filled_qty, remaining_qty, price, trigger_price, state, reject_reason,
            created_at, updated_at, leg_group_id)
        SELECT order_uid, run_id, correlation_id, broker_order_id, parent_order_uid, symbol, security_id, segment, side,
            order_type, product, qty, filled_qty, remaining_qty, _money_text(price), _money_text(trigger_price), state,
            reject_reason, created_at, updated_at, leg_group_id FROM orders;
        DROP TABLE orders;
        ALTER TABLE orders_v30 RENAME TO orders;
        CREATE INDEX IF NOT EXISTS idx_orders_run ON orders(run_id, state);
        CREATE INDEX IF NOT EXISTS idx_orders_broker_id ON orders(broker_order_id);

        CREATE TABLE fills_v30 (
            fill_id TEXT PRIMARY KEY,
            order_uid TEXT NOT NULL,
            run_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            qty INTEGER NOT NULL,
            price TEXT NOT NULL,
            costs_json TEXT NOT NULL,
            broker_trade_id TEXT,
            ts_utc TEXT NOT NULL,
            FOREIGN KEY(order_uid) REFERENCES orders(order_uid)
        );
        INSERT INTO fills_v30 (fill_id, order_uid, run_id, symbol, side, qty, price, costs_json, broker_trade_id, ts_utc)
        SELECT fill_id, order_uid, run_id, symbol, side, qty, _money_text(price), costs_json, broker_trade_id, ts_utc FROM fills;
        DROP TABLE fills;
        ALTER TABLE fills_v30 RENAME TO fills;
        CREATE INDEX IF NOT EXISTS idx_fills_run ON fills(run_id, ts_utc);

        CREATE TABLE positions_v30 (
            run_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            security_id TEXT NOT NULL,
            product TEXT NOT NULL,
            qty INTEGER NOT NULL,
            avg_price TEXT NOT NULL,
            realized_pnl TEXT NOT NULL DEFAULT '0',
            opened_at TEXT,
            updated_at TEXT NOT NULL,
            leg_group_id TEXT,
            ltp TEXT,
            ltp_ts TEXT,
            spot TEXT,
            PRIMARY KEY (run_id, symbol)
        );
        INSERT INTO positions_v30 (run_id, symbol, security_id, product, qty, avg_price, realized_pnl, opened_at, updated_at,
            leg_group_id, ltp, ltp_ts, spot)
        SELECT run_id, symbol, security_id, product, qty, _money_text(avg_price), _money_text(realized_pnl), opened_at,
            updated_at, leg_group_id, _money_text(ltp), ltp_ts, _money_text(spot) FROM positions;
        DROP TABLE positions;
        ALTER TABLE positions_v30 RENAME TO positions;

        CREATE TABLE trades_v30 (
            trade_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            qty INTEGER NOT NULL,
            entry_price TEXT NOT NULL,
            exit_price TEXT NOT NULL,
            entry_ts TEXT NOT NULL,
            exit_ts TEXT NOT NULL,
            gross_pnl TEXT NOT NULL,
            costs TEXT NOT NULL,
            net_pnl TEXT NOT NULL,
            branch TEXT,
            tag TEXT,
            reason TEXT
        );
        INSERT INTO trades_v30 (trade_id, run_id, symbol, side, qty, entry_price, exit_price, entry_ts, exit_ts, gross_pnl,
            costs, net_pnl, branch, tag, reason)
        SELECT trade_id, run_id, symbol, side, qty, _money_text(entry_price), _money_text(exit_price), entry_ts, exit_ts,
            _money_text(gross_pnl), _money_text(costs), _money_text(net_pnl), branch, tag, reason FROM trades;
        DROP TABLE trades;
        ALTER TABLE trades_v30 RENAME TO trades;
        CREATE INDEX IF NOT EXISTS idx_trades_run ON trades(run_id, exit_ts);

        CREATE TABLE drawdown_breakers_v30 (
            scope TEXT PRIMARY KEY,
            peak_equity TEXT NOT NULL DEFAULT '0',
            peak_date TEXT,
            current_equity TEXT NOT NULL DEFAULT '0',
            drawdown_pct TEXT NOT NULL DEFAULT '0',
            limit_pct TEXT NOT NULL,
            tripped INTEGER NOT NULL DEFAULT 0,
            tripped_at TEXT,
            released_at TEXT,
            release_reason TEXT,
            updated_at TEXT NOT NULL
        );
        INSERT INTO drawdown_breakers_v30 (scope, peak_equity, peak_date, current_equity, drawdown_pct, limit_pct, tripped,
            tripped_at, released_at, release_reason, updated_at)
        SELECT scope, _money_text(peak_equity), peak_date, _money_text(current_equity), _money_text(drawdown_pct),
            _money_text(limit_pct), tripped, tripped_at, released_at, release_reason, updated_at FROM drawdown_breakers;
        DROP TABLE drawdown_breakers;
        ALTER TABLE drawdown_breakers_v30 RENAME TO drawdown_breakers;

        CREATE TABLE drawdown_breaker_events_v30 (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope TEXT NOT NULL,
            action TEXT NOT NULL,
            drawdown_pct TEXT NOT NULL,
            reason TEXT,
            actor TEXT NOT NULL,
            ts_utc TEXT NOT NULL
        );
        INSERT INTO drawdown_breaker_events_v30 (id, scope, action, drawdown_pct, reason, actor, ts_utc)
        SELECT id, scope, action, _money_text(drawdown_pct), reason, actor, ts_utc FROM drawdown_breaker_events;
        DROP TABLE drawdown_breaker_events;
        ALTER TABLE drawdown_breaker_events_v30 RENAME TO drawdown_breaker_events;
        """,
    ),
    (
        31,
        "one_timestamp_format",
        # M32.9: every stored timestamp in `V31_TIMESTAMP_COLUMNS` becomes fixed-width UTC `YYYY-MM-DDTHH:MM:SS.ffffffZ`
        # (`_ts_text`, registered by the pre-step), so text order = time order across old and new rows. Date-only
        # columns (`*_date`, `date_from/to`, `ex_date`, `effective_from`, `valid_from/to`, `window_start/end`, `expiry`)
        # are not listed; a value without a zone is left as it is. `deployment_pnl` is keyed by `ts`: two snapshots of
        # one deployment at the same instant in two formats collapse into one row.
        """
        UPDATE alerts_outbox SET next_retry_at = _ts_text(next_retry_at), created_at = _ts_text(created_at), sent_at = _ts_text(sent_at);
        UPDATE audit_log SET ts_utc = _ts_text(ts_utc);
        UPDATE backtest_runs SET created_at = _ts_text(created_at);
        UPDATE bar_series SET first_ts = _ts_text(first_ts), last_official_ts = _ts_text(last_official_ts), last_checked_at = _ts_text(last_checked_at), updated_at = _ts_text(updated_at);
        UPDATE candle_coverage SET first_ts = _ts_text(first_ts), last_ts = _ts_text(last_ts), updated_at = _ts_text(updated_at);
        UPDATE commands SET created_at = _ts_text(created_at), processed_at = _ts_text(processed_at);
        UPDATE corporate_actions SET created_at = _ts_text(created_at);
        UPDATE deployment_logs SET ts = _ts_text(ts);
        UPDATE OR REPLACE deployment_pnl SET ts = _ts_text(ts);
        UPDATE deployments SET created_at = _ts_text(created_at), started_at = _ts_text(started_at), stopped_at = _ts_text(stopped_at), last_heartbeat_at = _ts_text(last_heartbeat_at), updated_at = _ts_text(updated_at);
        UPDATE drawdown_breaker_events SET ts_utc = _ts_text(ts_utc);
        UPDATE drawdown_breakers SET tripped_at = _ts_text(tripped_at), released_at = _ts_text(released_at), updated_at = _ts_text(updated_at);
        UPDATE events SET ts_utc = _ts_text(ts_utc);
        UPDATE fills SET ts_utc = _ts_text(ts_utc);
        UPDATE gate_batches SET created_at = _ts_text(created_at), finished_at = _ts_text(finished_at);
        UPDATE gate_runs SET started_at = _ts_text(started_at), finished_at = _ts_text(finished_at);
        UPDATE idempotency_keys SET created_at = _ts_text(created_at);
        UPDATE instruments SET master_synced_at = _ts_text(master_synced_at);
        UPDATE jobs SET created_at = _ts_text(created_at), updated_at = _ts_text(updated_at);
        UPDATE kill_switch_events SET ts_utc = _ts_text(ts_utc);
        UPDATE live_confirmations SET created_at = _ts_text(created_at), expires_at = _ts_text(expires_at), used_at = _ts_text(used_at);
        UPDATE nse_ingests SET fetched_at = _ts_text(fetched_at);
        UPDATE order_transitions SET ts_utc = _ts_text(ts_utc);
        UPDATE orders SET created_at = _ts_text(created_at), updated_at = _ts_text(updated_at);
        UPDATE paper_sessions SET first_seen = _ts_text(first_seen), last_seen = _ts_text(last_seen);
        UPDATE positions SET opened_at = _ts_text(opened_at), updated_at = _ts_text(updated_at), ltp_ts = _ts_text(ltp_ts);
        UPDATE promotion_reviews SET created_at = _ts_text(created_at);
        UPDATE risk_limits SET updated_at = _ts_text(updated_at);
        UPDATE run_locks SET acquired_at = _ts_text(acquired_at), heartbeat_at = _ts_text(heartbeat_at), expires_at = _ts_text(expires_at);
        UPDATE runs SET started_at = _ts_text(started_at), ended_at = _ts_text(ended_at);
        UPDATE schema_migrations SET applied_at = _ts_text(applied_at);
        UPDATE settings SET updated_at = _ts_text(updated_at);
        UPDATE signal_versions SET created_at = _ts_text(created_at), updated_at = _ts_text(updated_at);
        UPDATE strategy_presets SET created_at = _ts_text(created_at), updated_at = _ts_text(updated_at);
        UPDATE sync_runs SET started_at = _ts_text(started_at), finished_at = _ts_text(finished_at);
        UPDATE sync_tasks SET lease_expires_at = _ts_text(lease_expires_at), created_at = _ts_text(created_at), updated_at = _ts_text(updated_at);
        UPDATE trades SET entry_ts = _ts_text(entry_ts), exit_ts = _ts_text(exit_ts);
        UPDATE watchlist_items SET added_at = _ts_text(added_at);
        UPDATE watchlists SET created_at = _ts_text(created_at), updated_at = _ts_text(updated_at);
        """,
    ),
    (
        32,
        "sync_task_instrument",
        # M32.18: a manual (UI ingest) task names Dhan's `instrument` (e.g. FUTIDX); NULL = derived from the segment.
        """
        ALTER TABLE sync_tasks ADD COLUMN instrument TEXT;
        """,
    ),
    (
        33,
        "sync_task_repair",
        # Fix plan P4-1 (D-15, D-16): `kind` allows 'repair' (a hole inside a stored series). SQLite cannot change a CHECK
        # in place, so the table is rebuilt with every row and id kept (nothing references it by foreign key).
        # `series_no_data` holds the days Dhan answered a repair with no bar, so the audit never asks for them again.
        """
        CREATE TABLE sync_tasks_v33 (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            security_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            segment TEXT NOT NULL,
            tf TEXT NOT NULL,
            window_start TEXT NOT NULL,
            window_end TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'increment' CHECK (kind IN ('increment', 'rebase', 'backfill', 'repair')),
            priority INTEGER NOT NULL DEFAULT 100,
            state TEXT NOT NULL DEFAULT 'queued'
                CHECK (state IN ('queued', 'leased', 'done', 'failed', 'waiting_token', 'cancelled')),
            attempts INTEGER NOT NULL DEFAULT 0,
            lease_owner TEXT,
            lease_expires_at TEXT,
            last_error TEXT,
            run_id INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            instrument TEXT,
            UNIQUE (security_id, tf, window_end)
        );
        INSERT INTO sync_tasks_v33 (id, security_id, symbol, segment, tf, window_start, window_end, kind, priority, state,
            attempts, lease_owner, lease_expires_at, last_error, run_id, created_at, updated_at, instrument)
            SELECT id, security_id, symbol, segment, tf, window_start, window_end, kind, priority, state, attempts,
            lease_owner, lease_expires_at, last_error, run_id, created_at, updated_at, instrument FROM sync_tasks;
        DROP TABLE sync_tasks;
        ALTER TABLE sync_tasks_v33 RENAME TO sync_tasks;
        CREATE INDEX IF NOT EXISTS ix_sync_tasks_state ON sync_tasks(state, priority, id);
        CREATE TABLE IF NOT EXISTS series_no_data (
            security_id TEXT NOT NULL,
            tf TEXT NOT NULL,
            day TEXT NOT NULL,
            reason TEXT NOT NULL,
            task_id INTEGER,
            recorded_at TEXT NOT NULL,
            PRIMARY KEY (security_id, tf, day)
        );
        """,
    ),
    (
        34,
        "data_runs",
        # Fix plan P5-3: one row per data command run (written by `main`): what ran, how it ended, what it did. The
        # nightly, data-health and the dashboard read it; unfinished rows (ended_at NULL) are swept as 'interrupted'.
        """
        CREATE TABLE data_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            command TEXT NOT NULL,
            args_hash TEXT NOT NULL,
            started_at TEXT NOT NULL,
            ended_at TEXT,
            exit_code INTEGER,
            requests INTEGER NOT NULL DEFAULT 0,
            written INTEGER NOT NULL DEFAULT 0,
            skipped INTEGER NOT NULL DEFAULT 0,
            failed INTEGER NOT NULL DEFAULT 0,
            holes INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            host TEXT NOT NULL DEFAULT '',
            pid INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX idx_data_runs_command ON data_runs (command, started_at);
        """,
    ),
]


def _ensure_migrations_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )


def current_schema_version(conn: sqlite3.Connection) -> int:
    _ensure_migrations_table(conn)
    row = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations").fetchone()
    return int(row["v"]) if row else 0


def _repair_before_23(conn: sqlite3.Connection) -> None:
    """Migration 23 adds `errored` to the one-active-deployment-per-(strategy, mode) unique index. A database from before
    it may hold an errored deployment next to an active one (or two errored ones), which would make CREATE UNIQUE INDEX
    fail and the app refuse to start. Keep one row per (strategy, mode) — the non-errored active one, else the most
    recently updated errored one — and mark the older errored rows `stopped`, each audited. Migration 23 itself stays as
    applied (append-only rule)."""
    now = utc_iso()
    groups = conn.execute(
        "SELECT strategy_id, mode FROM deployments WHERE state IN ('preflight', 'running', 'pausing', 'paused', 'stopping', 'errored') "
        "GROUP BY strategy_id, mode HAVING COUNT(*) > 1"
    ).fetchall()
    for g in groups:
        rows = conn.execute(
            "SELECT deployment_id, state FROM deployments WHERE strategy_id = ? AND mode = ? "
            "AND state IN ('preflight', 'running', 'pausing', 'paused', 'stopping', 'errored') "
            "ORDER BY (state = 'errored'), updated_at DESC, deployment_id DESC",
            (g["strategy_id"], g["mode"]),
        ).fetchall()
        for r in rows[1:]:
            if r["state"] != "errored":
                continue  # two non-errored actives were already impossible under the old index
            conn.execute(
                "UPDATE deployments SET state = 'stopped', stopped_at = ?, updated_at = ?, "
                "error = COALESCE(error || ' · ', '') || 'stopped by migration 23 repair: superseded by ' || ? "
                "WHERE deployment_id = ?",
                (now, now, rows[0]["deployment_id"], r["deployment_id"]),
            )
            conn.execute(
                "INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES ('system', 'deployment.migration_repair', ?, ?, ?)",
                (r["deployment_id"], json.dumps({"from": "errored", "to": "stopped", "kept": rows[0]["deployment_id"], "migration": 23}), now),
            )


def _money_text(x):
    """v30's REAL -> decimal string, frozen here (not `db.money`) so the migration never changes after it shipped."""
    from decimal import Decimal, InvalidOperation

    if x is None:
        return None
    if isinstance(x, float):
        return str(Decimal(repr(x)))
    if isinstance(x, int):
        return str(x)
    try:
        return str(Decimal(str(x).strip()))
    except InvalidOperation:
        return str(x)


def _register_before_30(conn: sqlite3.Connection) -> None:
    conn.create_function("_money_text", 1, _money_text, deterministic=True)


def _ts_text(x):
    """v31's timestamp -> fixed-width UTC text, frozen here (not `clock`) so the migration never changes after it shipped.
    A value without a zone, or not a timestamp, is returned unchanged."""
    from datetime import datetime as _dt
    from datetime import timezone as _tz

    if x is None:
        return None
    try:
        dt = _dt.fromisoformat(str(x).strip().replace(" ", "T", 1))
    except ValueError:
        return x
    if dt.tzinfo is None:
        return x
    return dt.astimezone(_tz.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"


def _register_before_31(conn: sqlite3.Connection) -> None:
    conn.create_function("_ts_text", 1, _ts_text, deterministic=True)


V31_TIMESTAMP_COLUMNS: dict[str, tuple[str, ...]] = {
    'alerts_outbox': ('next_retry_at', 'created_at', 'sent_at'),
    'audit_log': ('ts_utc',),
    'backtest_runs': ('created_at',),
    'bar_series': ('first_ts', 'last_official_ts', 'last_checked_at', 'updated_at'),
    'candle_coverage': ('first_ts', 'last_ts', 'updated_at'),
    'commands': ('created_at', 'processed_at'),
    'corporate_actions': ('created_at',),
    'deployment_logs': ('ts',),
    'deployment_pnl': ('ts',),
    'deployments': ('created_at', 'started_at', 'stopped_at', 'last_heartbeat_at', 'updated_at'),
    'drawdown_breaker_events': ('ts_utc',),
    'drawdown_breakers': ('tripped_at', 'released_at', 'updated_at'),
    'events': ('ts_utc',),
    'fills': ('ts_utc',),
    'gate_batches': ('created_at', 'finished_at'),
    'gate_runs': ('started_at', 'finished_at'),
    'idempotency_keys': ('created_at',),
    'instruments': ('master_synced_at',),
    'jobs': ('created_at', 'updated_at'),
    'kill_switch_events': ('ts_utc',),
    'live_confirmations': ('created_at', 'expires_at', 'used_at'),
    'nse_ingests': ('fetched_at',),
    'order_transitions': ('ts_utc',),
    'orders': ('created_at', 'updated_at'),
    'paper_sessions': ('first_seen', 'last_seen'),
    'positions': ('opened_at', 'updated_at', 'ltp_ts'),
    'promotion_reviews': ('created_at',),
    'risk_limits': ('updated_at',),
    'run_locks': ('acquired_at', 'heartbeat_at', 'expires_at'),
    'runs': ('started_at', 'ended_at'),
    'schema_migrations': ('applied_at',),
    'settings': ('updated_at',),
    'signal_versions': ('created_at', 'updated_at'),
    'strategy_presets': ('created_at', 'updated_at'),
    'sync_runs': ('started_at', 'finished_at'),
    'sync_tasks': ('lease_expires_at', 'created_at', 'updated_at'),
    'trades': ('entry_ts', 'exit_ts'),
    'watchlist_items': ('added_at',),
    'watchlists': ('created_at', 'updated_at'),
}


# Data repairs run in the same transaction, just before the named migration's SQL (only when it is pending).
_PRE_REPAIRS = {23: _repair_before_23, 30: _register_before_30, 31: _register_before_31}
# Migrations that rebuild a table referenced by a foreign key: run with foreign keys off (SQLite's table-rebuild
# procedure; the pragma is a no-op inside a transaction, so it is set before BEGIN) and checked before COMMIT.
_REBUILDS = {30}


def _split_sql(sql: str) -> list[str]:
    """Statements of a migration, split where SQLite says a statement is complete (M32.10): a `;` inside a string
    literal or a trigger body does not end a statement."""
    out: list[str] = []
    buf = ""
    for piece in sql.split(";"):
        buf += piece + ";"
        if sqlite3.complete_statement(buf):
            stmt = buf.strip()
            if stmt.rstrip(";").strip():
                out.append(stmt)
            buf = ""
    if buf.rstrip(";").strip():
        out.append(buf.rstrip(";").strip())
    return out


def apply_migrations(conn: sqlite3.Connection) -> list[int]:
    """Apply all pending migrations idempotently and return newly applied versions."""
    with _MIGRATION_LOCK:
        _ensure_migrations_table(conn)
        applied_rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
        applied = {int(r["version"]) for r in applied_rows}
        newly_applied: list[int] = []

        for version, name, sql in MIGRATIONS:
            if version in applied:
                continue
            rebuild = version in _REBUILDS
            fk_was = conn.execute("PRAGMA foreign_keys").fetchone()[0] if rebuild else 0
            if rebuild:
                conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("BEGIN IMMEDIATE")
            try:
                fk_before = len(conn.execute("PRAGMA foreign_key_check").fetchall()) if rebuild else 0
                already = conn.execute(
                    "SELECT 1 FROM schema_migrations WHERE version = ?",
                    (version,),
                ).fetchone()
                if already is not None:
                    conn.execute("COMMIT")
                    applied.add(version)
                    continue
                repair = _PRE_REPAIRS.get(version)
                if repair is not None:
                    repair(conn)
                for stmt in _split_sql(sql):
                    conn.execute(stmt)
                if rebuild and len(conn.execute("PRAGMA foreign_key_check").fetchall()) > fk_before:
                    raise sqlite3.IntegrityError(f"migration {version} broke a foreign key")
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (version, name, utc_iso()),
                )
                conn.execute("COMMIT")
                applied.add(version)
                newly_applied.append(version)
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                if rebuild and fk_was:
                    conn.execute("PRAGMA foreign_keys=ON")
        return newly_applied
