# Frozen combined challenger forward validation — Dec 4, 2026

## Primary comparison
Combined vs original V5. Shooting blend and shrunk combined are descriptive secondary arms. Targets, source roster gates and statistical algorithms remain frozen. No production changes.

## Strict baseline audit
Run 47449692523: two committed confirmed pretip cards graded, all four arms 7/8, one perfect card each. All 69 identical rows: original Brier .2156362669565 / log loss .6235426581081; shooting .2168998966073 / .6249274209592; combined .2128166987964 / .6151402179162; shrunk .2137665990954 / .6182169791559. Excluded two posttip/reconstructed, nine nonconfirmed/conditional, three incomplete lineups, and one nonreceipt array. These earlier results are descriptive, not part of the new promotion cohort.

## Capture proof
Run 47449734030 completed successfully and generated one confirmed card at 23:50:07 UTC Dec 4, tip 00:00 UTC Dec 5, original source forecast 23:43:18 UTC. State file 401909450-20261204T235007172787Z-confirmed.json exists. Capture uses only near-tip confirmed fives, source age <=15 minutes and unchanged model targets; no expected-lineup receipts. No automatic recurring workflow has been enabled.

## Numerical gate
Prospective cohort starts Dec 4 ET. Minimum 100 paired cards and 30 distinct Eastern dates, positive lower bound of 20,000-replicate date-block paired hit-rate interval, nonregression in Brier and log loss on identical eligible rows. DNP-inclusive outcomes retained. Original receipt bytes must match the version at the first addition commit, and commit date must precede tip. Git timestamps are a persistence proxy, not independent publication proof. No automatic promotion; manual provenance and DNP coverage checks required. The new gate is implemented in nba_combined_confirmed_grade.yml; validation run 47449995236. Do not tune on prospective outcomes.
