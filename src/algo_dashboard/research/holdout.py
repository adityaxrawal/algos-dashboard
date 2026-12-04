"""Locked hold-out for signal research (QS-SIG-07, requirements §6.3).

Research code gets :meth:`Holdout.research_view`, which drops every row on or after the hold-out start, so nothing
it computes can see the hold-out. :meth:`Holdout.final_view` returns the whole panel for the one final run of a
pre-registration and refuses once the ledger holds a ``final`` row for it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from .ledger import ResearchLedger


class HoldoutError(RuntimeError):
    pass


@dataclass(frozen=True)
class Holdout:
    start: date

    @classmethod
    def last_months(cls, index: pd.DatetimeIndex, months: int = 12) -> Holdout:
        end = pd.Timestamp(index.max())
        return cls((end - pd.DateOffset(months=months)).date() + timedelta(days=1))

    def research_view(self, panel: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
        cut = pd.Timestamp(self.start)
        return {k: v[v.index < cut] for k, v in panel.items()}

    def final_view(self, panel: dict[str, pd.DataFrame], ledger: ResearchLedger, prereg: str) -> dict[str, pd.DataFrame]:
        if ledger.has_final(prereg):
            raise HoldoutError(f"{prereg} already had its final hold-out run (see {ledger.path}); a new attempt "
                               "needs a new prereg with a new, later hold-out")
        return panel
