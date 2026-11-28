"""Environment-driven configuration."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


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


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (no external dependency)."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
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
            os.environ.setdefault(k, v)


def _mask(secret: str) -> str:
    if not secret:
        return ""
    if len(secret) <= 4:
        return "****"
    return f"{secret[:2]}***{secret[-2:]}"


@dataclass
class Settings:
    dhan_client_id: str = ""
    dhan_access_token: str = ""
    paper_capital: float = 300_000.0
    data_dir: Path = field(default_factory=lambda: Path("data"))
    api_base: str = "https://api.dhan.co/v2"
    live_trading_enabled: bool = False
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_recipients: list[str] = field(default_factory=list)
    api_token: str = ""

    @classmethod
    def load(cls, env_file: str | Path = ".env") -> Settings:
        _load_dotenv(Path(env_file))
        live_raw = os.environ.get("LIVE_TRADING_ENABLED", "").strip().lower()
        cap_raw = os.environ.get("PAPER_CAPITAL", "300000").strip()
        try:
            paper_capital = float(cap_raw)
        except ValueError as exc:
            raise ValueError(f"invalid PAPER_CAPITAL={cap_raw!r}") from exc
        if paper_capital <= 0:
            raise ValueError(f"PAPER_CAPITAL must be > 0, got {paper_capital}")

        smtp_port_raw = os.environ.get("SMTP_PORT", "587").strip() or "587"
        rec_raw = os.environ.get("SMTP_TO", os.environ.get("ALERT_EMAIL_TO", "")).strip()
        recipients = [r.strip() for r in rec_raw.split(",") if r.strip()]
        return cls(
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
        }
