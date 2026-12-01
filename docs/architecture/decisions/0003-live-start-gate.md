# 0003 — Live start gate

**Context.** A live deployment sends real-money orders; one mis-click must not be enough.

**Decision.** `start` is refused unless: `LIVE_TRADING_ENABLED`; every pre-flight check passes (token ≥ 2 h, static IP
whitelisted, Dhan account kill switch inactive, funds ≥ capital, global max daily loss and max open positions set,
market open, platform kill switch off, fresh clean reconciliation, promotion gate); and a one-time token issued after
typing `<strategy> LIVE` is presented within 60 s (stored hashed, burned by an atomic UPDATE). Gates run before any
state change, so a refused start leaves no trace except the audit log. Live orders also obey minimum-size caps
(1 lot derivatives / ₹50,000 notional) until `max_position_value` is raised, which is audited.

**Consequences.** Several external calls per pre-flight (profile, IP, kill switch, funds, positions, orders). A gate
that cannot be evaluated counts as failed. Every gate has a negative test in `tests/test_live_m6.py`.
