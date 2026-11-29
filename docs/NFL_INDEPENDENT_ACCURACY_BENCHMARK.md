# Independent NFL Direct L1-GBDT Model — Validation & Design

## Why the legacy NFL feed had high error
1. **Noisy historical rolling blend & positive skew**: Predicting near-mean rolling averages overpredicted median yards by +5.7 to +5.8 yards on graded Week 5–12 V2 slates, producing ~30–34% overprojections by 10+ yards.
2. **Pre-game injury & inactive blind spots**: Grade audits showed 14.2% of rushing forecasts (60/424) and 22.8% of receiving forecasts (159/698) resulted in 0 yards, heavily driven by missing/stale roster availability feeds.
3. **Only 2 yardage markets**: Receptions and passing yards lacked pregame numerical projections with empirical error windows.

## New Independent Model (`nfl-independent-direct-l1-gbdt-v1`)
- **Direct Quantile (L1, `tau=0.5`) Histogram GBDT** trained strictly chronologically on prior completed regular-season games (`kickoff_utc < earliest_upcoming_kickoff_utc`).
- **40 no-lookahead pregame features**: multi-horizon stat & opportunity EWMA/medians (`last3`, `last5`, `ewma8`), target/carry team shares, snap share trends, Bayesian-shrunk efficiency (`eff16`), Vegas team spread & implied team total, dome/wind/temperature/rest, opponent position defense allowed, QB change & recent QB passing baseline, air yards / WOPR, teammate vacated carries/targets from injured players, and player practice/injury designations.
- **Live pregame injury gate**: Automatically excludes `Out`, `Doubtful`, `Inactive`, `IR`, `PUP`, and `Suspended` players via live Sleeper NFL + `nflverse` injury reports and feeds their vacated carries/targets to remaining teammates.

## Chronological Out-of-Sample Validation (2019–2024 Train → 2025 Held-Out Season)

| Market | Val N | New L1-GBDT MAE | Recent-3 Baseline MAE | MAE Reduction | New Overproj Rate | Baseline Overproj Rate |
|---|---:|---:|---:|---:|---:|---:|
| `rushing_yards` | 1,696 | **18.67** | 21.23 | **-12.1%** | **23.8%** | 36.9% |
| `receiving_yards` | 4,132 | **17.42** | 19.88 | **-12.4%** | **24.9%** | 36.1% |
| `receptions` | 4,132 | **1.34** | 1.48 | **-9.7%** | **28.0%** | 36.5% |
| `passing_yards` | 594 | **61.54** | 73.63 | **-16.4%** | **41.9%** | 45.0% |

*Error tolerance windows used for closeness confidence: ±10 rushing/receiving yards, ±1 reception, ±25 passing yards, conditional on player participation. No sportsbook lines or betting probabilities are implied.*
