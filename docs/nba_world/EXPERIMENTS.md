# NBA WORLD experiment registry

## WORLD V1 — frozen, no promotion
Commit 9ea756f685ff1b5e1ec10a9c759cf438605bb1fe, run 46170115841.
640 training games, 506 validation games, 142 archived evaluation games,
15,264 graded rows. All-player MAE (V5 -> WORLD): points 4.5944 -> 4.7150,
rebounds 1.8818 -> 2.1820, assists 1.3326 -> 1.4407, threes .9167 -> .9419.
Availability Brier .13131 -> .11760; threes fixed-event Brier .24689 -> .23385.
Top4 364/568 -> 366/568; Top10 872/1420 -> 891/1420.
28 raw box/grade conflicts excluded. November is exploratory and archived V5
is not necessarily identical to the current market-specific production stack.
Numerical performance rejected; availability and three-point probability are
research signals, not promoted.

## ANALOG V1 — independent non-neural challenger
Retrieve player-specific historical situations using time decay, teammate
composition, opponent's prior defense profile and home/away. Compare against
recency-only analogs, choose per market on December-February observations.
Separate March-April calibration of conditional and availability probabilities.
November paired grading uses immutable old targets and forecasts. No old
model features, stat estimates, or parameter weights imported. Explicitly
record no-history abstentions and source discrepancies. No promotion from
this already examined November test.

## Next source priority
Expand historical seasons and collect timestamped pregame roster/availability
information. Existing data are not sufficient to validate true coach intent or
defender matchup assignment. Do not claim tracking until actual source access
and coverage are established.

## Verified source reconciliation
Run 46168467075 checked 15,292 original rows. All 28 conflicts were confirmed in favor of archived grading using freshly retrieved final ESPN outcomes. A read-only correction ledger carries the original audit and hashes. Apply exact matched corrections to evaluation outcomes only; preserve all raw inputs and frozen forecasts. Six minutes differences remain separate. Original WORLD V1 results above remain unchanged.

## ANALOG V1 corrected outcome result
Run 46170454331: 15,292 rows across 142 games, all 28 corrections, zero remaining conflicts. Minutes MAE 5.0403 -> 4.7870; points MAE 4.5951 -> 4.5215, rebounds 1.8773 -> 1.8828, assists 1.3340 -> 1.3237, threes .91675 -> .92061. Top4 365/568 -> 364/568; Top10 unchanged 872/1420. No promotion. Corrected neural rerun 46170454318 lost on all numerical markets but Top4 385/568 and Top10 907/1420; neural rerun variation indicates nondeterminism requiring seed replication before claims.

## Expanded source acquired
Run 46170510786 acquisition: 1227 (2023), 1229 (2024), 1228 (2025) verified regular-season games; total 3684. Thirteen candidate games rejected (4,3,6 respectively); authoritative per-season rejection counts in source manifest. Expanded neural training in progress at registration.

## DISTRIBUTION V1
New architecture: independent learned conditional count survival functions using expanded historical examples, explicit teammate resource/role features, monotone threshold classifier, separate direct numerical and minutes regressors, and separate later calibration. Equal original target evaluation and own target descriptive metrics. No automatic promotion.

## Expanded WORLD neural result
Run 46170510786: 4325 training games, 142 evaluation games, zero remaining outcome conflicts. All played MAE V5 -> WORLD: points 4.59513 -> 4.61656, rebounds 1.87734 -> 1.96451, assists 1.33403 -> 1.40682, threes .91675 -> .91988. Top4 365/568 -> 388/568; Top10 872/1420 -> 905/1420. Three-point Brier .24689 -> .23382; availability Brier .13128 -> .11631. Still fails numerical promotion, November not prospective, seed replication needed.

## ACTION ABLATION V1
Independent PBP extraction uses verified event counts and fail-closed five-player substitution traces; no legacy PBP feature or rotation functions imported. Shot styles, assisted shot production, early/late stint minutes and prior opponent action volumes compared against identical box-only model, same training and calibration splits. Coverage and all trace rejection causes recorded. No tracking or exact defensive assignments claimed.

## ACTION ABLATION result
Run 46170964492: 142 games / 15,292 rows, 28 adjudicated corrections, zero remaining conflicts. Verified 1,016 historical regulation traces, 23,116 player action records and 22,087 stint records. Box-only Top4 397/568, Top10 922/1420; action Top4 398/568, Top10 913/1420. No material evidence that action features improve the overall system; rebounds probability worsened relative to box-only. Freeze this specific action representation, do not rescue-tune on November.

## Prospective test protocol
Freeze independent research forecasts from current ESPN schedule and current team roster identities only, no legacy model predictions or confirmed-starter claims. Use fixed box-only model architecture and original chronological train/cal splits. Capture actual observation times, pretip recheck, source hashes, own projection, full threshold survival and p_active. Grade the exact frozen artifact later. Own-target hit rates are descriptive, not comparable to different target definitions; no automatic production promotion. No scheduler is installed on main.

## Prospective collector correction
Run 46171305843 failed at ESPN scoreboard multi-day query HTTP 400 after training. No forecasts were frozen by that run. Use independent single-day ET schedule requests, final per-game pretip recheck, and an independently parsed last-five-day final-box refresh under the original UTC-day cutoff. Reconcile points, rebounds, team score and minutes before accepting final histories. Record all missing sources. No retroactive pretip certification.

## Ranking control
Separate old frontend ordering, old conditional probability ordering, old unconditional probability ordering, independent probabilities with common incumbent availability, and independent probabilities with independently predicted availability. Compare exact same event targets and candidate set; report market selection mix and game-cluster interval for improvements over old probability ordering. Prevent apparent gains due to sorting alone from being mistaken for model skill.

## Distribution V1 result
Run 46170755862: 130799 training and 15594 calibration rows, 142 November games, 15292 graded rows, 28 verified corrections. Direct MAE V5 -> new: points 4.5951 -> 4.5391, rebounds 1.8773 -> 1.8669, assists 1.3340 -> 1.3387, threes .91675 -> .91605. Top4 365/568 -> 394/568; Top10 872/1420 -> 946/1420. Brier lower across all four; rebounds interval includes zero; direct MAE intervals all include zero. Not prospective. Minutes 5.0403 -> 4.7499. No promotion.

## Prospective source and rank controls
Run 46171567847 successfully froze BOX_ONLY V1 forecasts: 13 games, 1836 rows, 707 eligible rows, no roster/schedule failures; one of 29 recent final source revalidations failed on '--' stat, retaining original valid record. SHA256 581047b1558229beb521af2d5a3f62122de5b7c7272e5059f35273679cccb9e6. Artifact retained 90 days, not permanent. Run 46171621824 confirmed old frontend rank equals unconditional probability ranking; independent box-only top4 397 vs 365 and top10 922 vs 872. New board heavily concentrated in threes; not proof of uniform market improvement.

## Direct prospective and paired grading
Train unchanged Distribution V1 on original chronology, serialize trusted fitted checkpoint, freeze independent forecasts. Grade same-event incumbent original targets against frozen independent survival distributions; report missing coverage, first pretip timing and separate within-30-minute cohort, with no claim of identical information. No production changes. No scheduled automation installed.

## Verified direct live freeze
Run 46172117518, 13 games, 1836 rows, 723 candidates, zero roster errors/skips; artifact 15273839919; checkpoint SHA256 3caea3424745e501b379877e6b6aaa74d90da6d7028485ab0f7e111d06831c2d, forecast SHA256 d93af550a51e9fdbf3399c1358d9f016f2ae3195aae460529bdc0289c9bd5b4f. Paired grade run 46172117540 verified artifact retrieval but all 13 games pending. No results established.

## Injury shadow
Independent source parsing and timestamp validation. ESPN-reported status, not official active designation. Missing/stale report does not certify active. Fresh OUT/DOUBTFUL only creates a separate abstention ranking; no changes to projections or calibrated probabilities and no promotion. Compare frozen original and gated rankings prospectively. Use exact verified saved direct checkpoint; no retraining.

## Verified injury shadow
Run 46173338702: identical direct checkpoint hash, 13 games, 1836 forecasts, 723 initial candidates, 10 abstained rows, zero source errors. Frozen SHA aa3e8df741b167e830cb7e68823087f51d586ab12e5c74ac8cc7a70513fa5233. Not yet outcome graded.

## Lineup conditioning V1
Independent source parser validates exact pretip five positional starters by roster identity and actual observation time. Separate source probe; no production usage rights inferred from public access. Conditional learner uses past starter configurations as training state; report strict archived confirmed evidence and explicitly nondeployable actual-starting-five oracle diagnostic separately. No manual probability inflation. If strict archive has no confirmed teams, no claim of pretip lineup benefit is permitted.

## Lineup conditional result
Run 46174066138: 142 evaluation games, zero confirmed pretip team lineups in first archives. With no confirmed lineup, augmented model Top4 404/568, Top10 928/1420 versus box 397/568 and 922/1420. This does NOT establish confirmed-lineup benefit. Diagnostic oracle uses actual starters on 262/284 teams: minutes MAE 4.8516 -> 4.4992, Top4 412/568, Top10 964/1420; unavailable future information, not deployable evidence. Source probe 46174066163 matched two games, four teams, zero confirmed, no retrieval errors. Predicted-lineup experiment freezes stage one on 2022-25 data and trains stage two using genuinely predicted starting fives from 2025-26 as-of features. No outcome starter labels in forecast state.

## First live slate paired grading
Grade the first immutable box, direct and later injury-shadow artifacts, verified by recorded SHA256. Shared reconciled final source per game, quarantine errors rather than invent outcomes, separate own-target and fixed-identical-event comparisons in both directions. No late forecast substitution. All comparisons remain research only.

## Additional chronological season replay
First-slate multi-grade run 46191584710 successfully verified the immutable artifacts but all 13 games pending. 2024-25 chronological replay compares rebuilt direct distribution and box-only heads plus fixed empirical control. Train before Feb 1 2024, calibrate before Apr 15 2024, test Oct 22 2024-Apr 13 2025. Evaluate full survival grid and common fixed empirical targets, count roster coverage, game-cluster intervals. This season was used in other training runs; the new split is not a globally untouched holdout. No production promotion.

## Spatial shot intelligence
Independent ESPN shot-location parquet data from SportsDataverse, four seasons. Verify per-player FGA, FGM and made threes against box scores; reject missing coordinates and count disagreements. Training-derived coordinate bins capture historical shot location, efficiency, opponent allowed spatial profiles. No inferred optical tracking or physical distance claims. Train prior to Feb 2025, calibrate Feb-Apr 2025, test 2025-26 season, paired identical rows with/without spatial features. No promotion until repeatable value.

## Predicted-lineup result and injury context intervention
Run 46191375739: 102435 first-stage rows, 1202/1420 correctly estimated starter slots and 111/284 exact fives. Matched box and predicted-lineup arms identical Top4 394/568, Top10 921/1420, no promotion. Freeze that representation. Direct checkpoint injury-context diagnostic isolates removal of consistently archived OUT teammates from current roster features. Removed athletes excluded from both arms; compare only unchanged remaining players and fixed archived targets. Distinguish own-team OUT from opponent-only effects; count erroneous OUT observations after the fact. Do not train against November, do not assign manual usage boosts. No production change.

## Spatial result and frozen calibration audit
Run 46192106079 reconciled 856287 shots across 103254 player-game records, tested 1229 games and 37851 player-game candidates. No material predictive gain from spatial bins; freeze this representation. Reliability audit of unchanged Direct V1 checkpoint on November archived targets and separately own targets: predeclared probability bins, coverage at .50/.60/.65/.70/.75/.80/.85/.90, observed hit rates and forecast gaps with game-cluster intervals, top1/4/10 market concentration. No rescue tuning or promotion from reused November sample.

## Season replay / injury context / calibration outcomes and fixed hybrid hypothesis
2024-25 replay 46191887850: 1228 games, 151948 market records. Empirical/box/direct Top4 2936/4912,3249/4912,3267/4912; Top10 6917/12280,7512/12280,7508/12280. Box lower fixed-target Brier in points/rebounds/assists, direct lower in threes; direct lower numerical MAE in points/rebounds/assists, box lower in threes (points/assists numerical differences tiny). Fixed routed hypothesis uses those heads, no further tuning. Equal blend predeclared alternative. Train before Feb 2025, calibrate before Apr 15 2025, replay 2025-26; compare empirical, box, direct, routed and blend with fixed empirical targets, own-target descriptive confidence coverage, game-cluster selection intervals. Prior research saw 2025-26 data, so not globally untouched.
Injury context 46192413176: 137 affected games, 502 removed players, 22 played despite OUT. Top4 385/548 ->376/548; Top10 901/1370 ->904/1370. Opponent-only zero changes reveal missing opponent personnel representation. Reject this simple intervention as overall upgrade.
Calibration audit 46192596366: fixed targets 7143; direct 70%+ 151/199, own targets 70%+ 46/58 (50 three-point selections); own 60%+ 700/1091, 65%+ 265/380, 75%+ 1/2. No 80%+ events. Same retrospective cohort; no claim of future high hit rate.

## Opponent personnel intelligence
Prior OUT context experiment exposed zero opponent-only response. New separate opponent feature layer summarizes likely roster personnel with prior minutes weights, box skill proxies, missing historical minutes, and shrunk participation-associated defensive team residuals relative to opponent's prior offensive baseline. Not individual causal defensive ratings or tracking. Paired same base architecture, training before Feb 2025, calibration before Apr 15 2025, test 2025-26 and frozen November archives. Fixed target comparisons. Unit test verifies that removing an opponent can change the feature state. No production change; actual forecast responsiveness and improvement require evaluation.

## Shared live grading against incumbent archives
Multi-arm grader now checks first V5 archive targets for each independently frozen arm using the exact same already-fetched validated final response. Record missing incumbent games and player rows, mismatched game/tipoff/identity, capture-time differences, and a within-30-minute subset separately. No later forecast replacement. V5 archived forecasts are not asserted to match the current production market-specific routing; a production-specific archive is still needed to establish a production head-to-head. Rerun on current main archive at execution, preserving original WORLD artifact hashes.

## Durable pretip archive
The three original frozen artifacts expire after 90 days. Preserve exact forecast JSON bytes (not model binary) on the isolated research branch under docs/nba_world/frozen/2026-11-28 with deterministic manifest, known hashes, original run and source commits. Existing bytes must never be overwritten. Workflow has contents write only to commit these scoped research files, no force push or main changes. A non-fast-forward failure requires retry, never overwrite. This is a retention mechanism, not new accuracy evidence.

## Hybrid replay result and prospective freeze
Run 46193278977: 1229 games, 151404 market rows. Top4 box 3315/4916, direct 3244, routed 3294, blend 3326; Top10 box 7675/12290, direct 7616, routed 7659, blend 7693. Blend-vs-box paired CIs overlap zero. Routed own target 70%+ 465/655 (637 threes); not comparable as same targets. Retain blend and routed as research challengers only. Opponent personnel run 46193513852: minimal overall gain; three-point numerical MAE improved in season, not established November probability gain. Freeze broad representation. Permanent archives verified run 46194136240, commit 4b70814baa53d658b83d848469e65abec485b67c, 5508 rows preserved. New combined prospective forecasts require matched prior frozen component inputs, fresh pretip schedule verification and actual current decision timestamp; skip started games. No retroactive first predictions, no production change.

## Same-information prospective cohort
Run 46194401357 verified initial hybrid forecasts: 12 games, 1692 rows and 632 candidates per arm; one started game skipped. Original slate still pending. New synchronized box/direct/blend/routed cohort uses shared extended historical state, same roster and injury receipt, same actual decision timestamp, same eligibility rule, and one final pretip check. Original direct checkpoint verified, box head rebuilt on original short training history and saved. Shared extended inference history is explicitly a new variant, not an exact replica of the original box forecast. Per-game bundles append only; source code changes do not overwrite earlier forecasts. First-slate archive remains intact. No promotion.
