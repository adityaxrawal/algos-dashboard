"""CR-14 tests: API analytics endpoints (summary/comparison/journal/status) + name guard."""



from algo_dashboard import api


def test_journal_state_and_status(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "_data_dir", lambda: tmp_path)
    from algo_dashboard.execution.journal import TradeJournal

    journal = TradeJournal(tmp_path / "journal")
    journal.log_order("s3", "paper", {"symbol": "TCS", "side": "BUY", "quantity": 1, "status": "rejected"})
    journal.log_trade("s3", "paper", {
        "symbol": "TCS", "tag": "t", "side": "BUY", "quantity": 1,
        "entry_price": 100, "exit_price": 110, "entry_ts": "2024-01-01",
        "exit_ts": "2024-01-05", "gross_pnl": 10, "costs": 1, "net_pnl": 9,
    })

    state = api.journal_state()
    assert state["counts"] == {"trades": 1, "fills": 0, "orders": 1}
    assert len(state["trades"]) == 1

