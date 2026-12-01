"""M15 — STR-10: scaffold PREVIEW over HTTP (the API never writes code to disk)."""

from __future__ import annotations

import requests
from test_research_api import srv  # noqa: F401


def test_preview_returns_files_and_the_cli_command_without_writing(srv):  # noqa: F811
    from algo_dashboard import scaffold

    r = requests.post(f"{srv.base}/api/v1/strategies/scaffold", json={"name": "http-demo", "kind": "mean-reversion"}, timeout=10)
    assert r.status_code == 200
    body = r.json()
    assert body["command"] == "algod new-strategy http-demo --kind mean-reversion"
    assert {f["path"] for f in body["files"]} == set(scaffold.render("http-demo", "mean-reversion"))
    assert "HYPOTHESIS" in next(f["content"] for f in body["files"] if f["path"].endswith("strategy.py"))
    assert not (scaffold.ROOT / "src/algo_dashboard/strategies/http_demo").exists()


def test_bad_requests_are_rejected(srv):  # noqa: F811
    url = f"{srv.base}/api/v1/strategies/scaffold"
    assert requests.post(url, json={"name": "Bad Name", "kind": "blank"}, timeout=10).status_code == 400
    assert requests.post(url, json={"name": "ok-name", "kind": "nope"}, timeout=10).status_code == 400
    assert requests.post(url, json={"name": "reference-sma", "kind": "blank"}, timeout=10).status_code == 409
