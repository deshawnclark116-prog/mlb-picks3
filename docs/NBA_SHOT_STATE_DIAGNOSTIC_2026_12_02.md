# NBA three-point state-change diagnostic — December 2, 2026

Research only. Production and the frozen independent top-four candidate are unchanged.

Source: main branch raw `nba/data/nba_v4_games_2026_27.jsonl`, blob 441c0c0c127715a9b39ac3ca47a7f42e7dbd9058, 311 unique games, 41 Eastern game dates, through December 1 ET. This is a reconstructed played-only component experiment, not a full challenger replay and not a first-seen prospective test. No sportsbook inputs. The raw box-score source is accepted as supplied; external authenticity was not independently verified.

Eligibility: at least eight prior appearances, at least four starts in the prior eight appearances. This is a prior-role proxy, not an actual current lineup gate. Every eligible played appearance supplies three targets (1+, 2+, 3+). All games on a date are evaluated before any date's outcomes enter history. Early: November 9–20 (794 appearances, 2,382 threshold rows); late: November 21–December 1 (701 appearances, 2,103 threshold rows). No candidate selection or promotion based on these already consulted periods.

## Diagnostic A: shooting state

Slow prior mirrors `nba_shooting_forward.ability`: beta(21.6,38.4), weighted last 80 appearances, 20-game half-life. Baseline attempt distribution is weighted empirical history (20-game half-life), not the trained lineup-conditioned challenger PMF. Fast prior uses beta(7.2,12.8), four-game half-life. Adaptive shooting uses prior regime-change odds .15/.85 and recent four-game beta-binomial likelihood ratio under independent league-centered beta(7.2,12.8) versus the slow posterior excluding those four games; the resulting weight blends slow and fast predictive probabilities. Fast volume uses four-game empirical weights. Dynamic volume blends fast and slow using abs(recent mean - older mean) / sqrt(max(1, older sample variance)*(1/4+1/older n)); blend weight clipped to [0,.85] after (z-1)/2. The combined arm applies both mixture weights. Probabilities integrate beta-binomial survival over the attempt PMF.

| Arm | Early Brier | Late Brier | Early logloss | Late logloss |
| --- | ---: | ---: | ---: | ---: |
| Slow | .16818 | .17001 | .51407 | .51366 |
| Fast shooting | .16950 | .16938 | .51709 | .51213 |
| Adaptive shooting | .16833 | .16986 | .51438 | .51321 |
| Fast volume | .16904 | .17269 | .51683 | .52060 |
| Adaptive volume | .16815 | .17090 | .51366 | .51588 |
| Both adaptive | .16831 | .17075 | .51400 | .51545 |

Actual-attempt oracle (diagnostic only, never a deployable predictor) late Brier: slow .12516, fast .12552, adaptive .12517. Faster efficiency is not consistently advantageous. At 2+ specifically, slow vs fast early .19008 vs .19192; late .20639 vs .20622.

## Diagnostic B: minutes and per-minute attempts

Keep the slow efficiency prior. Forecast a discrete attempt PMF by integrating a gamma-Poisson shot rate over prior minutes outcomes. Rate posterior uses weighted attempt count and weighted exposure plus 60 pseudo-minutes at the player's slow observed rate. Compare 20- and 4-game half-lives independently for minutes and rate. The blend is 50% empirical PMF and 50% fast-minutes/slow-rate PMF. No actual future minutes or attempts used.

| Arm | Early Brier | Late Brier | Early logloss | Late logloss | Late attempt MAE |
| --- | ---: | ---: | ---: | ---: | ---: |
| Empirical | .168176 | .170013 | .514072 | .513657 | 1.57388 |
| Exposure slow | .168683 | .169480 | .503116 | .503733 | 1.57398 |
| Fast minutes | .168415 | .170239 | .502077 | .505792 | 1.58038 |
| Fast rate | .169337 | .170419 | .504501 | .505611 | 1.58822 |
| Both fast | .169056 | .171143 | .503431 | .507564 | 1.59154 |
| Fixed blend | .168142 | .169985 | .502022 | .505710 | 1.57631 |

Exposure distributions reduce logloss in both periods, without clear consistent Brier or attempt point-error gains. The fixed blend has directionally better Brier in both periods but negligible differences. Preserve this as a distribution-shape hypothesis only; no claim of significance or top-four gains.

## Jerome audit (standalone, conditional on playing)

Last six (minutes, made, attempts): (27,3,9), (29,7,12), (25,1,8), (27,2,6), (27,1,7), (27,0,4). Latest four: 4/25, hit 2+ in 1/4. Prior two: 10/21.
Slow posterior efficiency .34122, fast .31201; slow empirical expected attempts 7.2957, fast 7.1026. Baseline p2 .72225, fast efficiency .66567, adaptive efficiency .70404; efficiency change weight .32187. Slow/fast expected minutes 29.074/28.070; slow exposure p2 .69853, fast minutes exposure .68197. These are not live-card probabilities.

## Disposition

Reject blanket fast recency as a production change. Do not use recent misses alone as a hard veto. Preserve the exposure-PMF hypothesis for a new prospective test with the actual frozen lineup-conditioned shot PMF, existing rounded targets, availability gate, first-seen receipts, same-row Brier/logloss, top-four hit rate and date-block paired intervals. Follow existing registry promotion gate: >=100 complete paired cards and >=30 game dates, strictly positive paired hit interval and no proper-score regression. No new production schedule or automated prospective capture has been enabled here. The raw season contains only played appearances and cannot validate availability/DNP predictions.
