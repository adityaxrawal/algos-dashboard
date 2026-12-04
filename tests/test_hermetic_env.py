"""Tests must not leak broker/SMTP credentials into later tests: a later Settings.load() would build a real
DhanClient against api.dhan.co (the ops preflight test did, and timed out when the network was slow)."""

from __future__ import annotations

import os


def test_a_leaks_credentials_the_way_a_loaded_env_file_does():
    os.environ["DHAN_CLIENT_ID"] = "1111111111"  # _load_dotenv writes os.environ directly, outside monkeypatch
    os.environ["DHAN_ACCESS_TOKEN"] = "token"


def test_b_starts_without_the_leaked_credentials():
    assert "DHAN_CLIENT_ID" not in os.environ and "DHAN_ACCESS_TOKEN" not in os.environ
