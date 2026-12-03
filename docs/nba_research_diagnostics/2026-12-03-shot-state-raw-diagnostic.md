# December 3 — recurring misses and shooting opportunity audit

Research only. No production, shooting-hybrid, or combined statistical changes. No picks vetoed or thresholds altered. All historical results below are consulted diagnostics, not new prospective evidence.

## Evidence

- Raw current-season box dataset: 322 unique completed games through the December 2 Eastern slate; source is the project's supplied raw dataset, not independently verified external boxes.
- Executed forensic archive audit: Actions run 47199427319. Report: `docs/nba_research_diagnostics/2026-12-03-recurring-misses.json`. 201 archive files, 193 timestamp-matched graded pretip game archives, 123 with no eligible starter card, eight missing grades, 70 with full cards, 1,784 eligible events, 280 top-four events. Archive date span November 5–December 2 ET. Original V5 probabilities/targets, not historical combined challenger probabilities.
- December 2 three-model outcome receipt: state branch `nba_research_forward/combined_replay/2026-12-02-three-model-grade.json`. Select latest genuine pretip common snapshot per game; exclude posttip reconstructions. Nine matched cards, seven with specialist eligibility, only one with fully confirmed lineup.

## Jerome

Last five played games November 25–December 2: 5/29 from three, 1/5 at 2+ threes, minutes 25,27,27,27,28; attempts 8,6,7,4,4. Original V5 last archived December 1 and 2 predictions: target 2, unconditional probabilities .6732 and .6618, both missed (0,1); confirmed starters, top-four reconstructed ranks 3 and 4, minutes forecasts 27.84 and 27.29 vs 27 and 28 actual. FGA forecasts 17.09 and 16.64 vs 14 in both. The direct 3PA forecast field is null in these grade rows. Role detector NO_STRONG_CHANGE on both; minutes were not the primary observed forecast failure. The initial combined December 2 card was computed after tipoff and is excluded from the prospective comparison.

Before December 2, the last four appearances vs preceding eight: 6.25 vs 8.375 3PA/game; .16 vs .402985 conversion; 26.5 vs 30.375 minutes; attempts/minute ratio .85539. Conversion flag yes; per-minute volume flag no under the fixed .8 screen. After December 2: 5.25 vs 8.625 3PA/game; .190476 vs .333333 conversion; 27.25 vs 28.875 minutes; attempts/minute ratio .644994. Per-minute volume flag yes, conversion flag no under fixed 15-percentage-point screen. This is evidence of evolving opportunity, not proof of diminished true shooting skill.

## Raw fixed-target diagnostic (separate from archived forecast audit)

Chronological by Eastern game date; update histories only after all games of date. Only played player-games with >=12 prior played games, >=4 starts in last eight, >=4 attempts/game and >=50% hit rate at 2+ threes in the older eight of the last twelve appearances. Evaluate actual next-game 2+ 3PM; no future lineup or outcome used for eligibility. Cold = at least three misses of the previous four at 2+. Other flags: recent four vs older eight, minutes/game ratio <=.85; attempts/minute ratio <=.8; conversion drop >=.15 with recent >=20 attempts and older >=30. Groups overlap except cold/not cold. Older hit rate is descriptive, not a calibrated forecast.

| Group | Games | Hits | Actual hit rate | Older eight mean hit rate |
|---|---:|---:|---:|---:|
| All | 590 | 367 | .6220 | .6983 |
| No cold flag | 497 | 321 | .6459 | .7067 |
| Cold | 93 | 46 | .4946 | .6532 |
| Cold and at least one other flag | 65 | 34 | .5231 | .6904 |
| Cold only | 28 | 12 | .4286 | .5670 |
| Attempt rate down | 138 | 80 | .5797 | .6830 |
| Conversion down | 47 | 25 | .5319 | .8112 |
| Attempt rate and conversion down | 6 | 4 | .6667 | .8333 |

Cold groups differ in historical hit rate; repeated player observations are correlated; no confidence intervals, causal claims or calibrated incremental gains established. This sample is distinct from historical V5 eligible forecasts. Do not use the cold flag to modify scores.

## Actual V5 archive audit

Original top-four threes with prior attempt-rate decline: 13/18 hits, mean forecast .71894; conversion decline 3/4 hits, mean forecast .714125. All eligible three-point rows: attempt-rate decline 32/50 hits vs 30.7603 expected; conversion decline 5/10 vs 5.8733 expected. A hard exclusion would have discarded successful picks. Across all markets, strict same-target recurrence screen (3+ misses in prior four eligible forecasts, mean prior p >=.55) has only three subsequent eligible examples, two hits, zero top-four examples. Ten player-target combinations meet current historical watchlist definition; not a blacklist. Watchlist includes Tyrese Maxey 3+ rebounds, Jalen Johnson 1+ threes, Kingston Flemings 4+ assists, Brandin Podziemski 4+ rebounds, Oso Ighodaro 3+ assists, Jaden McDaniels 6+ rebounds, Isaac Okoro 1+ threes, Devin Booker 3+ rebounds, Walker Kessler 2+ assists, Stephon Castle 2+ threes. Their four eligible forecast dates can be nonconsecutive. Jerome has only two qualifying recent 2+ confirmed top-four receipts, so raw-history case tracking is separate from strict recurrence watchlist.

## Forward protocol (no changes to model)

Record pretip model/version, timestamp, lineup confidence, target, probability, eligibility/fallback, and any frozen diagnostic flags. Grade exact target using completed box and player/team identity. Record actual minutes, FGA, 3PA, 3PM, assists/rebounds, forecast residual, and role detector state. Do not infer assist opportunities from realized assists alone. Distinguish minutes/attempt-rate/efficiency/context issues and unresolved residuals; no causal classification without supporting information. Keep first-seen and final pretip receipts separately. Compare all three models on matched source timestamps, targets and candidate sets. Current candidate architecture remains unchanged; existing promotion gate (>=100 matched complete cards, >=30 distinct dates, positive paired date-block hit interval and proper-score nonregression) still governs. Additional raw diagnostics are shadow-only and have no live card effect. This audit did not install recurring capture or alter lineup integration.
