# Soccer moneyline research registry — 2026-12-15

Production incumbent: soccer-wide-prior-result-poisson-v1. Unchanged. Three-way 90-minute team-win outcomes; draws count as losses for team-win selection. No market prices in research features; no profitability or official bet claims.

## Frozen baseline audit
Run 49626449343, source commit 4d57002255086b453e8f41311ebf892ad738f6c4.
Nov 21–Dec 13: 929/1982 correct (46.8718%); 513 draws among losses; 50%+ 233/375, 60%+ 14/20, 70%+ none. All receipt/result pairs reconciled internally.

## Independent direct result classifiers
Run 49627303192, commit e6e34380026f104f9bd043814932849700d46ab4. 96 leagues, 13,593 source games, 6,041 training observations before 2026-11-20, exact original capture dates for forecasts. 1,971 matched final scores; 11 excluded due to missing/changed source finals. No original probabilities used as features. Predict H/D/A labels directly, from opponent-adjusted score strength, form, rest and league scoring environment. Original same-game comparator 927/1971, Brier .629690, logloss 1.046557. Logistic 970/1971, Brier .611589, logloss 1.022260, paired date-block Brier delta CI [-.026203,-.011468]; 70%+ 76/106; 80%+ 13/15. Nonlinear 986/1971, Brier .621445, logloss 1.038749, CI [-.020389,.001758]; 70%+ 116/172; 80%+ 37/51. Logistic primary candidate due to probability fidelity, nonlinear separate comparator. No promotion; retrospective reconstructed features on already inspected original cohort, 23 dates. No rescue tuning on this cohort.

## New information branch
Shot-creation control experiment commit d6efc483095f19c7e8847e6079402d7e9eb22b41, run 49627493362. Football-data raw historical shot/SOT/corner counts only; no market columns. Same direct learner with score-only vs shot inputs, same historical cohort, chronological season separation. Reconstructed incumbent uses original Poisson formulas. Results pending at time of registry creation.

## Promotion contract
Freeze primary specification before prospective testing. Independent new receipts strictly before fixture, exact ordered team identities, same matched games and forecast timing, actual three-way result including draws. Require at least 500 matched games across at least 30 distinct dates, paired date-block Brier improvement with 95% interval below zero, no logloss or winner-rate regression; inspect confidence bands and league coverage. Do not promote on small high-confidence groups or merely increase probability scale. Reject/retain based on prospective evidence. Real prices required for any profitability conclusions.

## Completed shot-creation experiment — 49627493362

All 30 source files fetched, 9,613 matches, 9,610 valid shot records. Four forward seasonal cohorts, total 5,188 tested matches. Reconstructed incumbent vs score-only logistic vs shot-creation logistic correct team winners: 2023-24 739/1558 vs 827 vs 834; 2024-25 758/1559 vs 828 vs 826; 2025-26 716/1559 vs 792 vs 805; 2026-27 239/512 vs 273 vs 273. Total 2452 vs 2720 vs 2738. Shot classifier beat reconstructed incumbent on paired Brier in all four seasons (each 95% date-block interval negative). However, shot vs score-only paired Brier intervals all cross zero. Shot classifier 70%+ 476/644, 80%+ 136/175, with small strata. No promotion: new shot evidence does not yet establish significant incremental lift over stronger score-only control, and historical reconstruction is not prospective. Freeze these specifications; next independent new-source research should target actual player availability, starting lineups, attacking roles, xG and goalkeeping, with as-of evidence and matched controls. Do not rescue tune reused holdouts.
