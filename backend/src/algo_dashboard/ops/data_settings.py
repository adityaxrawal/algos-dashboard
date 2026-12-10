"""Fix plan P5-5: the data commands' tunables in one typed place. Defaults are the values the code used as constants;
`ALGOD_NIGHTLY_*` environment variables (or `.env`) override them, validated."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, fields

from .launchd import NIGHTLY_NSE_DATASETS

_KNOWN_DATASETS = ("bhavcopy", "bhavcopy_legacy", "delivery_mto", "fo_ban", "fo_bhavcopy", "fo_bhavcopy_legacy",
                   "index_close", "participant_oi")


@dataclass(frozen=True)
class DataCommandSettings:
    step_timeout_s: int = 30 * 60          # a step without its own limit
    nse_timeout_s: int = 2 * 3600          # nse-fetch and data-audit
    sync_timeout_s: int = 6 * 3600         # data-sync --once
    catch_up_days: int = 60                # how far back the gap-aware windows reach (P2-5)
    retry_wait_s: int = 300                # the one retry after a retryable exit (D-11)
    token_horizon_hours: int = 3           # warn at the start when the Dhan token lapses within this
    nse_datasets: tuple[str, ...] = NIGHTLY_NSE_DATASETS

    @classmethod
    def load(cls, env: Mapping[str, str] | None = None) -> DataCommandSettings:
        env = os.environ if env is None else env
        values: dict[str, object] = {}
        for f in fields(cls):
            raw = env.get(f"ALGOD_NIGHTLY_{f.name.upper()}", "").strip()
            if not raw:
                continue
            if f.name == "nse_datasets":
                names = tuple(x.strip() for x in raw.split(",") if x.strip())
                bad = [n for n in names if n not in _KNOWN_DATASETS]
                if not names or bad:
                    raise ValueError(f"ALGOD_NIGHTLY_NSE_DATASETS: unknown dataset(s) {bad or raw!r}")
                values[f.name] = names
                continue
            try:
                num = int(raw)
            except ValueError as exc:
                raise ValueError(f"ALGOD_NIGHTLY_{f.name.upper()}={raw!r} is not a whole number") from exc
            if num < 1:
                raise ValueError(f"ALGOD_NIGHTLY_{f.name.upper()} must be at least 1, got {num}")
            values[f.name] = num
        return cls(**values)  # type: ignore[arg-type]
