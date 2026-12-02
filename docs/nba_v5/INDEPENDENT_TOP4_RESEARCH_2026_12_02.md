# Independent NBA top-four research — 2026-12-02
Production V5 unchanged; exact original model whole-number targets only, no odds.

Historical benchmark: 63 eligible games, 179/252 (71.03%), Brier .206356. Current four-market rules replayed on frozen archives, not a claim of exact historical browser display. No expected-starter cards in this cohort.
- Round 1 archive rerankers: all rejected on later dates.
- Round 2 raw classifier: 177/252; fixed blend 179/252, Brier .203737.
- Round 3 minutes mixture: 173/252; independent minutes median MAE 3.9097 vs 4.3048, not sufficient for promotion.
- Round 4 lineup-aware shooting: factorized 180/252, blend 182/252 (72.22%), Brier .201508. 203/369 threes modeled. Standalone modeled-threes Brier .209265 vs .222616. Hit-rate CI includes zero.
- Round 5 rebound/assist pool: 179/252; direct 181/252 (71.83%), Brier .200963. 427/767 eligible modeled. Direct modeled rebounds Brier .229965 vs .236910; assists .236007 vs .237659. CI includes zero.
- Public board recovery: 100 commits, 23 cards, 4 newly recovered; 19 overlap. Commit time proxy, not browser proof. No under-15-minute forecast recovered.
All historical samples are consumed. No rescue tuning or production promotion.

Primary prospective hypothesis: round-four fixed 50/50 shooting blend on original targets, leaving other markets unchanged. Factorized and direct are secondary. Capture latest pretip source and source commit; freeze full candidate probabilities and card membership in nba-independent-top4-state. Grade only completed boxes with identity checks; DNP separately, played-only hit rate, unconditional Brier includes DNP. Before promotion require at least 100 full paired game cards and 30 distinct dates, positive paired date-block confidence interval on hit-rate improvement and no Brier/log-loss degradation on same original targets. No automatic promotion. Repeated testing on a future sample invalidates its untouched status.
Recurring schedule not installed. Branch-only manual/push workflows; no production or NHL changes.
