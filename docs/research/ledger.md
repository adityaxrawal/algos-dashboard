# Research ledger

Every signal or strategy test run, including failures (QS-SIG-05). Append only: never edit or delete a row; a wrong
row gets a correction row. `config` is a hash of the exact configuration: distinct hashes per prereg = the number of
trials for the Deflated Sharpe. `run` is `research` or `final` (the one hold-out run). Written by
`algo_dashboard.research` (see `docs/research/README.md`); a hand-written row follows the same columns.

| date | prereg | run | config | what changed | window | result | decision |
|---|---|---|---|---|---|---|---|
