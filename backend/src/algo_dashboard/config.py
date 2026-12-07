"""Environment-driven configuration."""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_DOTENV_LOCK = threading.Lock()
# resolved Path -> (mtime_ns, {key: value_applied_by_dotenv})
_DOTENV_STATE: dict[Path, tuple[int, dict[str, str]]] = {}


_SYMBOL_RE = re.compile(r"^[A-Za-z0-9_.&-]+$")


def validate_symbol(value: str) -> str:
    """Like validate_safe_name, but also allows '&' (NSE symbols such as M&M, J&KBANK)."""
    if not value or value in {".", ".."} or ".." in value or not _SYMBOL_RE.fullmatch(value):
        raise ValueError(f"invalid symbol: {value!r}")
    return value


def validate_safe_name(value: str, label: str = "name") -> str:
    """Reject empty names, '.', '..', path separators, and unsafe characters."""
    if (
        not value
        or value in {".", ".."}
        or ".." in value
        or "/" in value
        or "\\" in value
        or not _SAFE_NAME_RE.fullmatch(value)
    ):
        raise ValueError(f"invalid {label}: {value!r}")
    return value


def ensure_within(path: Path, base_dir: Path) -> Path:
    """Ensure ``path`` resolves inside ``base_dir``."""
    resolved_base = base_dir.resolve()
    resolved_path = path.resolve()
    if not resolved_path.is_relative_to(resolved_base):
        raise ValueError(f"path {path} escapes base directory {base_dir}")
    return path


def _parse_dotenv(path: Path) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        k = key.strip()
        v = value.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        elif " #" in v:
            v = v.split(" #", 1)[0].strip()
        if k:
            parsed[k] = v
    return parsed


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader with mtime-based hot-reload (respecting explicit env overrides)."""
    if not path.exists():
        return
    resolved = path.resolve()
    with _DOTENV_LOCK:
        try:
            mtime_ns = resolved.stat().st_mtime_ns
        except OSError:
            return
        prev = _DOTENV_STATE.get(resolved)
        if prev is not None and prev[0] == mtime_ns:
            return
        prev_applied = prev[1] if prev is not None else {}
        parsed = _parse_dotenv(resolved)
        new_applied: dict[str, str] = {}

        # Remove keys deleted from .env if they still hold the old dotenv value
        for old_k, old_v in prev_applied.items():
            if old_k not in parsed and os.environ.get(old_k) == old_v:
                os.environ.pop(old_k, None)

        for k, v in parsed.items():
            cur = os.environ.get(k)
            if cur is None or (k in prev_applied and cur == prev_applied[k]):
                os.environ[k] = v
                new_applied[k] = v
            elif k in prev_applied:
                # Key was overridden externally (e.g. test monkeypatch or shell); keep override
                new_applied[k] = prev_applied[k]

        _DOTENV_STATE[resolved] = (mtime_ns, new_applied)


def _mask(secret: str) -> str:
    if not secret:
        return ""
    if len(secret) <= 4:
        return "****"
    return f"{secret[:2]}***{secret[-2:]}"


def _isolation(raw: str) -> str:
    mode = raw.strip().lower() or "thread"
    if mode not in ("thread", "process"):
        raise ValueError(f"DEPLOYMENT_ISOLATION must be 'thread' or 'process', got {raw!r}")
    return mode


@dataclass
class Settings:
    dhan_client_id: str = ""
    dhan_access_token: str = ""
    paper_capital: float = 1_000_000.0
    data_dir: Path = field(default_factory=lambda: Path("data"))
    api_base: str = "https://api.dhan.co/v2"
    live_trading_enabled: bool = False
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_recipients: list[str] = field(default_factory=list)
    api_token: str = ""
    max_concurrent_backtests: int = 2
    simulated_feed: bool = False
    deployment_isolation: str = "process"  # "process" (one child process per deployment, default) | "thread" (one loop thread each)

    @classmethod
    def load(cls, env_file: str | Path = ".env") -> Settings:
        _load_dotenv(Path(env_file))
        live_raw = os.environ.get("LIVE_TRADING_ENABLED", "").strip().lower()
        cap_raw = os.environ.get("PAPER_CAPITAL", "1000000").strip()
        try:
            paper_capital = float(cap_raw)
        except ValueError as exc:
            raise ValueError(f"invalid PAPER_CAPITAL={cap_raw!r}") from exc
        if paper_capital <= 0:
            raise ValueError(f"PAPER_CAPITAL must be > 0, got {paper_capital}")

        smtp_port_raw = os.environ.get("SMTP_PORT", "587").strip() or "587"
        rec_raw = os.environ.get("SMTP_TO", os.environ.get("ALERT_EMAIL_TO", "")).strip()
        recipients = [r.strip() for r in rec_raw.split(",") if r.strip()]
        mcb_raw = os.environ.get("MAX_CONCURRENT_BACKTESTS", "2").strip() or "2"
        try:
            max_bt = int(mcb_raw)
        except ValueError as exc:
            raise ValueError(f"invalid MAX_CONCURRENT_BACKTESTS={mcb_raw!r}") from exc
        if max_bt < 1:
            raise ValueError(f"MAX_CONCURRENT_BACKTESTS must be >= 1, got {max_bt}")
        return cls(
            max_concurrent_backtests=max_bt,
            simulated_feed=os.environ.get("SIMULATED_FEED", "").strip().lower() in ("1", "true", "yes", "on"),
            deployment_isolation=_isolation(os.environ.get("DEPLOYMENT_ISOLATION", "process")),
            dhan_client_id=os.environ.get("DHAN_CLIENT_ID", ""),
            dhan_access_token=os.environ.get("DHAN_ACCESS_TOKEN", ""),
            paper_capital=paper_capital,
            data_dir=Path(os.environ.get("ALGO_DATA_DIR", "data")),
            live_trading_enabled=live_raw in ("1", "true", "yes", "on"),
            smtp_host=os.environ.get("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com",
            smtp_port=int(smtp_port_raw),
            smtp_user=os.environ.get("SMTP_USER", "").strip(),
            smtp_password=os.environ.get("SMTP_PASSWORD", "").strip(),
            smtp_recipients=recipients,
            api_token=os.environ.get("ALGO_API_TOKEN", "").strip(),
        )

    @property
    def has_dhan_credentials(self) -> bool:
        return bool(self.dhan_client_id and self.dhan_access_token)

    @property
    def has_smtp_credentials(self) -> bool:
        return bool(self.smtp_user and self.smtp_password and self.smtp_recipients)

    def masked_summary(self) -> dict[str, Any]:
        return {
            "dhan_credentials_configured": self.has_dhan_credentials,
            "dhan_client_id_masked": _mask(self.dhan_client_id),
            "live_trading_enabled": self.live_trading_enabled,
            "paper_capital": self.paper_capital,
            "data_dir": str(self.data_dir),
            "smtp_configured": self.has_smtp_credentials,
            "smtp_host": self.smtp_host,
            "smtp_port": self.smtp_port,
            "smtp_user": self.smtp_user,
            "smtp_recipients": list(self.smtp_recipients),
            "api_token_required": bool(self.api_token),
            "deployment_isolation": self.deployment_isolation,
        }
