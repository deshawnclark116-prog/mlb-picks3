# NBA top-four research continuation — 2026-12-04

All results below are retrospective diagnostics on an already consulted cohort, not independent validation. Production V5 and the frozen combined challenger remain unchanged. No sportsbook data, target substitutions, or new official prediction receipts.

## Frozen cohort
80 complete confirmed-original-top-four cards, November 7–December 3, 23 dates, 320 selected events and 2,115 eligible rows. Baseline 224/320, rank one 53/80, perfect cards 20/80. All eligible rows Brier .2400938063, log loss .6729403525. All played; cannot validate DNP forecasts.

## Completed experiments

- Mean-preserving shooting dispersion: 227/320, rank one 58/80, 20 perfect cards. Paired overall hit-rate improvement interval [-.02446,.04211]. No promotion; replacing the original half of the frozen shooting blend on December 2 did not improve selections or proper scores.
- Probability contract consistency: zero conditional fallbacks among 2,115 eligible rows; normalizing that pathway made no change. Run 47448032231. Reject it as explanation for this cohort's misses, retain as source QA concern.
- Cross-market attribution: within-game nearest probability matched residual differences relative to threes: rebounds +.02518 (229 pairs, 95% CI [-.05361,.10904]), assists +.05254 (233, [-.03452,.12170]), points +.00745 (160, [-.06744,.10047]). No blanket market boosts. Run 47448282131.
- Factorized physical opportunity proxies: 1,041/1,043 rebound/assist rows modeled. Direct opportunity worlds 214/320, rank one 57/80, 19 perfect cards, same-row Brier .2383712862, log loss .6694245921. Mean-preserving worlds 212/320, rank one 55/80, 16 perfect, Brier .2393184836. Direct paired hit interval [-.06640625,0]; anchored [-.07192,-.00882]. Direct rebound MAE 2.14766 -> 2.10331, assist MAE 1.71256 -> 1.70659. Reject both as complete selection replacements. The team credited-rebound and teammate made-basket pools are box-score proxies, not tracking-measured rebound chances/potential assists. Run 47448706745.

## New objective (pre-result declaration)
Game-relative pairwise ranker vs matched pointwise XGBoost classifier. Identical pregame features, same architecture budget, prior-season training strictly before March 1, 2026; separate historical calibration March 1 through September 30. Training targets are pregame weighted historical count proxies; evaluation retains the exact original V5 rounded target and confirmed starter gate. All evaluation queries precede any same-day outcomes. Historical actual starter labels are training proxies; not prospectively verified. Rank scores are mapped to probabilities using separate prior-season data. Compare top-four, rank one, perfect cards, same-row Brier/log loss, paired date-block uncertainty. No parameter rescue or promotion from reused outcomes. New source/independent forward evidence required for promotion. Workflow: nba_game_relative_ranking.yml.

## Forward gate
At least 100 complete paired cards across at least 30 game dates, positive paired day-block hit interval, nonregression in same-row Brier/log loss, DNP-inclusive coverage. Only actual confirmed pretip challenger receipts enter official comparison. Posttip reconstructions and expected lineups remain diagnostic.

## Game-relative ranking result (run 47449088356)
824 training games / 28,208 rows; 335 separate calibration games / 11,542 rows; 2,111/2,115 modeled evaluation rows. Conventional pointwise: 223/320, rank one 60/80, 22 perfect cards, same-row Brier .2387607772, log loss .6702941409, paired hit CI [-.05921,.04412]. Pairwise: 221/320, rank one 61/80, 21 perfect, Brier .2382168083, log loss .6693131976, paired CI [-.07792,.05319]. Reject full-card replacement. No further tuning using these 80 outcomes; preserve ranking architecture as frozen research only. Next: grade genuinely pretip confirmed combined receipts and build forward comparison infrastructure rather than optimize on the burned cohort.
