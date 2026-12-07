"""DeploymentManager: isolated lifecycle orchestration for (strategy, mode) workers."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import Settings
from ..data.ws_feed import TELEMETRY_BUS
from ..errors import AppError, ConflictError, atomic_write_json
from .runner import TradingLoop

logger = logging.getLogger(__name__)

VALID_MODES = ("paper", "live")


@dataclass
class _WorkerHandle:
    strategy: str
    mode: str
    loop: TradingLoop
    thread: threading.Thread
    stop_event: threading.Event


class DeploymentManager:
    """Manages isolated (strategy, mode) configurations and background TradingLoop threads."""

    def __init__(self, config_dir: Path | None = None, data_dir: Path | None = None) -> None:
        settings = Settings.load()
        self.data_dir = data_dir or settings.data_dir
        self.config_dir = config_dir or (self.data_dir.parent / "config" if (self.data_dir.parent / "config").exists() else Path("config"))
        self.deployments_dir = self.config_dir / "deployments"
        self.deployments_dir.mkdir(parents=True, exist_ok=True)
        self._workers: dict[tuple[str, str], _WorkerHandle] = {}
        self._starting: set[tuple[str, str]] = set()
        self._lock = threading.Lock()

    def _validate_strategy_mode(self, strategy: str, mode: str | None = None) -> None:
        from ..config import validate_safe_name

        validate_safe_name(strategy, "strategy")
        if mode is not None and mode not in VALID_MODES:
            raise ValueError(f"mode must be one of {VALID_MODES}")

    def _base_config_path(self, strategy: str) -> Path:
        from ..config import ensure_within

        self._validate_strategy_mode(strategy)
        path = ensure_within(self.config_dir / f"{strategy}.json", self.config_dir)
        if not path.exists():
            raise FileNotFoundError(f"Unknown strategy config: {strategy}")
        return path

    def _override_path(self, strategy: str, mode: str) -> Path:
        from ..config import ensure_within

        self._validate_strategy_mode(strategy, mode)
        return ensure_within(self.deployments_dir / f"{strategy}.{mode}.json", self.deployments_dir)

    def load_config(self, strategy: str, mode: str) -> dict[str, Any]:
        if mode not in VALID_MODES:
            raise ValueError(f"mode must be one of {VALID_MODES}")
        base = json.loads(self._base_config_path(strategy).read_text())
        override_path = self._override_path(strategy, mode)
        if override_path.exists():
            override = json.loads(override_path.read_text())
            for k, v in override.items():
                if k == "params" and isinstance(v, dict) and isinstance(base.get("params"), dict):
                    base["params"] = {**base["params"], **v}
                else:
                    base[k] = v
        base["mode"] = mode
        return base

    def update_config(self, strategy: str, mode: str, patch: dict[str, Any]) -> dict[str, Any]:
        if mode not in VALID_MODES:
            raise ValueError(f"mode must be one of {VALID_MODES}")
        self._base_config_path(strategy)
        allowed_keys = {
            "capital", "bar_interval_min", "poll_seconds", "square_off",
            "entry_start", "entry_end", "slippage_bps", "allow_overnight",
            "max_loss_per_day_inr", "max_loss_per_week_inr",
            "max_positions", "params", "symbols",
        }
        with self._lock:
            if "symbols" in patch:
                handle = self._workers.get((strategy, mode))
                if handle and handle.thread.is_alive():
                    raise ConflictError(
                        f"Stop {strategy} ({mode}) worker before changing instruments",
                        error_code="WORKER_RUNNING_SYMBOLS_LOCKED",
                    )
                hb = self._read_heartbeat(strategy, mode)
                st = self._read_state(strategy, mode)
                if (hb and hb.get("positions")) or (st and st.get("position_tags")):
                    raise ConflictError(
                        f"Close open positions in {strategy} ({mode}) before changing instruments",
                        error_code="OPEN_POSITIONS_SYMBOLS_LOCKED",
                    )

            current = self.load_config(strategy, mode)
            for k, v in patch.items():
                if k in allowed_keys:
                    if k == "params" and isinstance(v, dict):
                        current["params"] = {**current.get("params", {}), **v}
                    else:
                        current[k] = v
            current["mode"] = mode
            atomic_write_json(self._override_path(strategy, mode), current)
        TELEMETRY_BUS.emit("log", {"msg": f"Updated {strategy} ({mode}) config"}, worker=f"{strategy}:{mode}")
        return current

    def _read_heartbeat(self, strategy: str, mode: str) -> dict[str, Any] | None:
        path = self.data_dir / "journal" / f"heartbeat-{strategy}-{mode}.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            return None

    def _read_state(self, strategy: str, mode: str) -> dict[str, Any] | None:
        path = self.data_dir / "journal" / f"state-{strategy}-{mode}.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            return None

    def list_deployments(self) -> list[dict[str, Any]]:
        strategies = sorted(p.stem for p in self.config_dir.glob("*.json"))
        out: list[dict[str, Any]] = []
        with self._lock:
            active_keys = {k: (h.thread.is_alive(), h.loop._paused) for k, h in self._workers.items()}

        for strat in strategies:
            for mode in VALID_MODES:
                cfg = self.load_config(strat, mode)
                hb = self._read_heartbeat(strat, mode)
                st = self._read_state(strat, mode)
                is_alive, is_paused = active_keys.get((strat, mode), (False, False))
                status = "stopped"
                if is_alive:
                    status = "paused" if is_paused else (hb.get("status") if hb else "running")
                elif hb and hb.get("kill_switch"):
                    status = "halted"
                out.append({
                    "strategy": strat,
                    "mode": mode,
                    "timeframe": cfg.get("timeframe") or "intraday",
                    "status": status,
                    "is_running": is_alive,
                    "is_paused": is_paused,
                    "config": cfg,
                    "heartbeat": hb,
                    "strategy_state": (hb or {}).get("strategy_state") or (st or {}).get("strategy_state") or {},
                })
        return out

    def telemetry(self, strategy: str, mode: str) -> dict[str, Any]:
        cfg = self.load_config(strategy, mode)
        hb = self._read_heartbeat(strategy, mode)
        st = self._read_state(strategy, mode)
        with self._lock:
            handle = self._workers.get((strategy, mode))
            is_alive = bool(handle and handle.thread.is_alive())
            is_paused = bool(handle and handle.loop._paused) if is_alive else False
        return {
            "strategy": strategy,
            "mode": mode,
            "is_running": is_alive,
            "is_paused": is_paused,
            "config": cfg,
            "heartbeat": hb,
            "strategy_state": (hb or {}).get("strategy_state") or (st or {}).get("strategy_state") or {},
            "position_tags": (st or {}).get("position_tags") or {},
        }

    def start(self, strategy: str, mode: str, confirm_live: bool = False) -> dict[str, Any]:
        if mode not in VALID_MODES:
            raise ValueError(f"mode must be one of {VALID_MODES}")
        settings = Settings.load()
        if mode == "live":
            if not settings.live_trading_enabled:
                raise PermissionError(
                    "Live trading is disabled: set LIVE_TRADING_ENABLED=true in .env"
                )
            if not confirm_live:
                raise PermissionError(
                    "Live trading requires explicit confirmation (confirm_live=true)"
                )
            if not settings.has_dhan_credentials:
                raise ValueError("Dhan credentials required for live trading")

        raise AppError(
            "No strategies registered: deployment start is disabled until the strategy plugin milestone (docs/project/roadmap.md)",
            error_code="NO_STRATEGIES",
            http_status=503,
        )

    def stop(self, strategy: str, mode: str) -> dict[str, Any]:
        self._validate_strategy_mode(strategy, mode)
        with self._lock:
            handle = self._workers.get((strategy, mode))
        if not handle or not handle.thread.is_alive():
            return {"status": "already_stopped", "strategy": strategy, "mode": mode}
        handle.stop_event.set()
        handle.thread.join(timeout=5.0)
        still_alive = handle.thread.is_alive()
        return {
            "status": "stopping" if still_alive else "stopped",
            "strategy": strategy,
            "mode": mode,
            "still_alive": still_alive,
        }

    def pause(self, strategy: str, mode: str) -> dict[str, Any]:
        self._validate_strategy_mode(strategy, mode)
        with self._lock:
            handle = self._workers.get((strategy, mode))
        if not handle or not handle.thread.is_alive():
            raise ValueError(f"Worker {strategy} ({mode}) is not running")
        handle.loop.pause()
        TELEMETRY_BUS.emit("log", {"msg": f"Paused {strategy} ({mode})"}, worker=f"{strategy}:{mode}")
        return {"status": "paused", "strategy": strategy, "mode": mode}

    def resume(self, strategy: str, mode: str) -> dict[str, Any]:
        self._validate_strategy_mode(strategy, mode)
        with self._lock:
            handle = self._workers.get((strategy, mode))
        if not handle or not handle.thread.is_alive():
            raise ValueError(f"Worker {strategy} ({mode}) is not running")
        handle.loop.resume()
        TELEMETRY_BUS.emit("log", {"msg": f"Resumed {strategy} ({mode})"}, worker=f"{strategy}:{mode}")
        return {"status": "running", "strategy": strategy, "mode": mode}

    def square_off(self, strategy: str, mode: str) -> dict[str, Any]:
        self._validate_strategy_mode(strategy, mode)
        with self._lock:
            handle = self._workers.get((strategy, mode))
        if not handle or not handle.thread.is_alive():
            raise ValueError(f"Worker {strategy} ({mode}) is not running")
        handle.loop.square_off()
        TELEMETRY_BUS.emit("alert", {"msg": f"Force square-off executed for {strategy} ({mode})"}, worker=f"{strategy}:{mode}", level="warning")
        return {"status": "squared_off", "strategy": strategy, "mode": mode}

    def reset_kill_switch(self, strategy: str, mode: str) -> dict[str, Any]:
        from ..config import ensure_within
        from .runner import _atomic_write_json

        self._validate_strategy_mode(strategy, mode)
        with self._lock:
            handle = self._workers.get((strategy, mode))
        if handle and handle.thread.is_alive():
            handle.loop.reset_kill_switch()
        else:
            journal_dir = self.data_dir / "journal"
            hb_path = ensure_within(journal_dir / f"heartbeat-{strategy}-{mode}.json", journal_dir)
            if hb_path.exists():
                hb = json.loads(hb_path.read_text())
                hb["kill_switch"] = False
                if hb.get("status") == "halted":
                    hb["status"] = "stopped"
                _atomic_write_json(hb_path, hb)
        TELEMETRY_BUS.emit("log", {"msg": f"Reset kill-switch for {strategy} ({mode})"}, worker=f"{strategy}:{mode}")
        return {"status": "reset", "strategy": strategy, "mode": mode}

    def kill_all(self) -> dict[str, Any]:
        with self._lock:
            handles = list(self._workers.values())
        affected: list[str] = []
        for h in handles:
            if h.thread.is_alive():
                try:
                    h.loop.risk.engage_kill_switch()
                    h.loop.square_off()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("kill_all square-off failed for %s:%s: %s", h.strategy, h.mode, exc)
                h.stop_event.set()
                affected.append(f"{h.strategy}:{h.mode}")
        for h in handles:
            if h.thread.is_alive():
                h.thread.join(timeout=3.0)
        TELEMETRY_BUS.emit("alert", {"msg": f"EMERGENCY KILL ALL triggered ({len(affected)} workers)"}, worker="system", level="error")
        return {"status": "killed_all", "affected": affected}

    def kill_all_layered(
        self,
        *,
        dhan_client=None,
        confirm_dhan_killswitch: bool = False,
        ack_timeout_s: float = 3.0,
    ) -> dict[str, Any]:
        """Execute 3-layer kill switch: Layer 1 engine -> Layer 2 direct API -> optional Layer 3."""
        from .killswitch import KillSwitchCoordinator

        with self._lock:
            handles = list(self._workers.values())
        live_loops = [h.loop for h in handles if h.thread.is_alive()]
        coord = KillSwitchCoordinator()
        l1 = coord.trigger_layer1(live_loops)
        for h in handles:
            if h.thread.is_alive():
                h.thread.join(timeout=ack_timeout_s)
        unacked = [h for h in handles if h.thread.is_alive()]
        l2 = None
        if unacked or dhan_client is not None:
            l2 = coord.trigger_layer2(dhan_client=dhan_client, ack_timeout_s=0.0 if not unacked else ack_timeout_s)
        l3 = None
        if confirm_dhan_killswitch and dhan_client is not None:
            l3 = coord.trigger_layer3(dhan_client, confirmed=True)
        TELEMETRY_BUS.emit("alert", {"msg": "Layered kill switch executed", "l1": l1, "l2": l2, "l3": l3}, worker="system", level="error")
        return {"status": "killed_layered", "layer1": l1, "layer2": l2, "layer3": l3}
