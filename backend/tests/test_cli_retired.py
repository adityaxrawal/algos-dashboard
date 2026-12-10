"""Retired data commands are gone (fix plan P3-1, P3-2, P3-6): the parser rejects them before anything runs.

A rejected command line exits 1, never 2: exit 2 means only "Dhan rejected the token" (`exit_codes.AUTH`)."""

from __future__ import annotations

import pytest

from algo_dashboard import cli
from algo_dashboard.exit_codes import AUTH, PARTIAL
from algo_dashboard.testing.fake_sources import FakeDhan


@pytest.fixture
def client(tmp_path, monkeypatch):
    fake = FakeDhan()
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_client", lambda settings: fake)
    return fake


@pytest.mark.parametrize("argv", [
    ["collect-bars", "--symbols", "ABC:123", "--interval", "5"],
    ["fo-reference-check", "--from", "2025-01-01", "--to", "2025-01-31", "--fetch"],
    ["fetch-history", "--symbols", "ABC:123", "--oi"],
    ["no-such-command"],
], ids=["collect-bars", "fo-reference-check --fetch", "fetch-history --oi", "typo"])
def test_a_rejected_command_line_exits_1_and_sends_nothing(client, capsys, argv):
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == PARTIAL != AUTH
    assert "usage: algod" in capsys.readouterr().err
    assert client.calls == []


def test_help_still_exits_0(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
