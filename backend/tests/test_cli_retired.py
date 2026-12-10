"""Retired data commands (fix plan P3-1): one release of a notice pointing at data-sync, then removal."""

from __future__ import annotations

import pytest

from algo_dashboard import cli
from algo_dashboard.testing.fake_sources import FakeDhan


def test_collect_bars_prints_the_notice_and_sends_nothing(tmp_path, monkeypatch, capsys):
    client = FakeDhan()
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_client", lambda settings: client)
    with pytest.raises(SystemExit) as exc:
        cli.main(["collect-bars", "--symbols", "ABC:123", "--interval", "5"])
    assert exc.value.code == 2
    assert "algod data-sync" in capsys.readouterr().err
    assert client.calls == []
