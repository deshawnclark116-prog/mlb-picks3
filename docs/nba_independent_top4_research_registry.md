# Independent NBA top-four research — December 2, 2026

Production V5 unchanged. All research predictions retain the original rounded
model targets, four featured markets, active gate, and historical starter
evidence. No sportsbook data. Reconstructed card evaluation, not proof of a
published card or future performance. No automatic promotion.

## Completed diagnostics
- Exact current-rule audit: 63 games, 179/252 hits (71.03%), Brier .206356.
  123 of 186 graded last archives had no qualifying starter card; no expected
  starters in this historical sample. Existing archive stops at T-15 minutes.
- Archive-trained logistic/tree/empirical/ensemble rerankers: rejected.
- Raw distribution: 177/252; fixed blend 179/252, Brier .203737. Not promoted.
- Minutes mixture: 431 paired players, MAE 4.3048 to 3.9097 (9.18% improvement),
  81.2% nominal 80% interval coverage; top-four 173/252. Preserve minutes
  component for research; reject full replacement.
- Shooting: 203 of 369 eligible three-point rows modeled with complete
  archived five-man lineups. Factorized 3PA/3PM Brier .222616 to .209265;
  fixed blend 182/252, Brier .201508; hit CI crosses zero.
- Rebound/assist pool: 427/767 eligible specialized rows. Direct opportunity
  181/252, Brier .200963; pool alone 179/252. No promotion.
- Teammate identities: standalone 178/252, blend 180/252; aggregate composition
  has better same-row Brier than the identity-specific head (.230945 vs .231630).
  No demonstrated incremental advantage of the added teammate identities.
- Published-board recovery: 100 commits, 23 cards (67/92), 19 overlap existing,
  four newly recovered. No under-15-minute cards recovered. Commit times are
  a publication proxy, not browser exposure evidence.
- Final composition: run the fixed shooting blend with direct rebound/assist
  probabilities and untouched points; second arm shrinks rebound/assist toward
  incumbent. Already consulted outcomes: no further tuning or promotion.

## Freeze and prospective validation
- Five initial shooting receipts on separate nba-independent-top4-state branch.
  Primary candidate remains the predeclared shooting blend; independent grading
  run completed with five pending games and no outcomes yet.
- Branch-push workflows exist; recurring capture/grade scheduling is not
  verified. No production schedule changes.
- For a future promotion, require at least 100 complete paired game cards on
  at least 30 distinct game dates; paired day-block 95% hit-rate improvement
  interval strictly above zero, Brier/logloss nonregression on identical event
  rows, and acceptable DNP-inclusive coverage. Report expected versus confirmed
  starters, playing-time performance, per-market scores and all-four-hit counts.
  Use a predeclared candidate and adjust for multiple comparisons if expanded.
- Do not interpret repeated historical comparisons as independent evidence.
  The historical all-played sample cannot validate DNP forecasts. Pre-October
  training uses actual historical starter roles, not current final lineups;
  reconstructed box histories are not timestamped source snapshots.
- Reopen architecture research for genuinely new source data or fresh
  prospective evidence, not additional optimization against the 63 cards.

## Reproduction
- Audit 46991757082; raw 46992104827; minutes 46992642244;
  shots 46993153654; recovery 46993405797; pool corrected 46994853417;
  teammate identity 46995090929; first-seen capture 46994963369;
  first-seen grader 46995177822.

## December 4 — rank calibration forensic audit
80 complete confirmed-starter original V5 four-market last-pretip cards Nov7–Dec3, 320 exact timestamp-matched grades. Hits by rank 53/59/57/55 of 80; mean p .75531875/.696185/.66805875/.65008125; sole misses 10/5/6/8. Rank1 includes 61 three-point props; rank position confounded with market and target; no proof rank penalty works. 20 perfect cards,29 three-hit,26 two-hit,5 one-hit,0 zero-hit. Dec2 combined rank hits7/8/6/8 of9 (7 fully modeled:5/6/6/6); challenger sample separate. New .github/workflows/nba_rank_one_forensics.yml commit66df1a3c8c9ece903368d4085067a7ccf0c6095b, run47320201220 compares exact matched shot attempt/minute errors, conversion proxy, target-stratified calibration, unchanged-mean Poisson reference, actual-attempt oracle (diagnostic only). No new rank penalty, target changes or production changes. Results pending.

### December 4 continued — distribution shape, not mean suppression
Corrected forensic V2 result: 59 rank-one three-point rows matched,40 hits,mean p .75601864,hit .67796610, mean makes1.76297119 vs actual1.76271186. 2+ subset14,8 hits,p .74419286,actual .57142857. Rank2–4 shots121,84 hits,p .68223719. Missing18 exact raw box joins and1 missing forecast across all shot rows. Historical attempt-rate × conditional minutes is proxy only, not simulated count. Actual-attempt oracle cannot be used live; no causal inference. Instrumentation PR168, regression run47320753514 passed 28 tests and exact all-old-array comparisons; native actual shot count vs empirical scaled same-draw proxy kept distinct. PR remains draft, production untouched. New pre-October raw-count dispersion experiment commit d109312177c284a0e384239dbf886732fe4f6e04: same-team recency-weighted prior raw mean, negative-binomial alpha fitted by likelihood in three fixed mean bands; raw pre-March fit and March–September validation, refit pre-October, apply to frozen original conditional means and unchanged integer targets with same P(active). Poisson control; compare same-row probabilities and reranked cards, no rank penalty. Transfer of dispersion from raw prior mean to V5 mean is an assumption; archived evaluation already consulted, no promotion without fresh independent evidence. Pending result.

Dispersion run47446238252 calculations succeeded; save step failed non-fast-forward after registry commit. Recovered exact logged JSON into diagnostics. Raw training6925, validation3036; negative binomial improved held-out raw NLL in all three mean bands. Frozen pre-October alpha .3093130294/.1022069478/.0656041062. 80 cards original224/320, Poisson223/320, dispersion227/320; rank1 53/80,55/80,58/80; rank1 mean p .75531875/.75840979/.72366595; Brier top4 .21031011/.20960932/.20471360; same original rows .21031011/.21003328/.20945960. All-four20/18/20, >=3 49/52/52. No promotion: consulted sample, small effects, raw-mean to V5 conditional mean transfer. Freeze alpha and target contract. Next paired uncertainty and prospective shadow, not additional fit to 80 outcomes.
