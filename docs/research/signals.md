# Accepted signals

Signals that passed every signal-acceptance check of `docs/project/quant-system-requirements.md` §6.1 (QS-SIG-06).
Rows are added by `SignalRegister.accept`; a retired signal gets a note below the table, not a deleted row.

| id | version | horizon | kind | accepted | evidence | rationale |
|---|---|---|---|---|---|---|
| momentum-12-1 | 1 | 21 | score | 2026-12-05 | reports/eq-mom-12-1-001-momentum-12-1-v1-research.md | Stocks with the highest returns over the past year, excluding the latest month, keep outperforming for months (Jegadeesh & Titman 1993): investors under-react to news and trends persist. Reported for Indian equities too (NSE publishes NIFTY200 Momentum 30). The latest month is skipped because it tends to reverse. |
| low-vol-252 | 1 | 21 | score | 2026-12-05 | reports/eq-lowvol-001-low-vol-252-v1-research.md | Leverage-constrained investors buy high-volatility 'lottery' stocks for market exposure and bid them up, leaving low-volatility stocks cheap (Frazzini & Pedersen 2014; Ang et al. 2006). Reported for India by Agarwalla, Jacob, Varma & Vasudevan (2014) and Joshipura & Joshipura (2016). |
| high-52w | 1 | 21 | score | 2026-12-05 | reports/eq-52wh-001-high-52w-v1-research.md | Traders anchor on the 52-week high and under-react to news that pushes a stock towards it; the price then drifts up as the news is absorbed (George & Hwang 2004). India evidence: none verified before testing. |

**Note (2026-12-05, M20).** The three signals were tested before any was accepted, so their reports show no overlap.
The §6.1 overlap rule was then checked pairwise on the same research panel (mean per-date rank correlation,
`signal_eval.overlap`): momentum-12-1 / low-vol-252 −0.011, momentum-12-1 / high-52w 0.578, low-vol-252 / high-52w
0.412. All < 0.7. Accepted by the owner 2026-12-05.
