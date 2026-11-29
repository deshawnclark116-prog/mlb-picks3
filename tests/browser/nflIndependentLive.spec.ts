import { test, expect } from '@playwright/test';

const tomorrow = new Date(Date.now() + 48 * 3600_000).toISOString();
const before = new Date(Date.now() - 3600_000).toISOString();

const research = {
  schema: 'NFL_INDEPENDENT_DIRECT_LIVE_PREGAME_V1',
  model_version: 'nfl-independent-direct-l1-gbdt-v1',
  status: 'LIVE_PREGAME_RESEARCH_AVAILABLE',
  source_state: 'VERIFIED_PUBLISHED_SOURCE',
  generated_at_utc: before,
  trained_through_season_week: '2026-W11',
  research_only: true,
  official_bets: 0,
  prospective_calibration_verified: false,
  games_forecast: 1,
  players_forecast: 2,
  rows_forecast: 4,
  games: [
    {
      game_id: '401873087',
      season: 2026,
      week: 12,
      home: 'CIN',
      away: 'NO',
      home_name: 'Cincinnati Bengals',
      away_name: 'New Orleans Saints',
      kickoff_utc: tomorrow,
      forecast_at_utc: before,
      total_line: 47.5,
      players_forecast: 2,
      rows_count: 4,
      players: [
        {
          player: "Ja'Marr Chase",
          player_id: '00-0036900',
          team: 'CIN',
          position: 'WR',
          reported_status: 'ACTIVE_UNVERIFIED',
          active_or_starter_certified: false,
          recent_opportunities_3g: 10.3,
          history_games: 70,
          predictions: { receiving_yards: 81.4, receptions: 6.2 },
          prior_recent3: { receiving_yards: 84.0, receptions: 6.5 },
          projection_accuracy_confidence: {
            receiving_yards: {
              probability_within_window_if_plays: 0.42,
              window_plus_or_minus: 10,
              historical_validation_n_in_bin: 320,
              metric: 'PROB_ACTUAL_WITHIN_ERROR_WINDOW_OF_OWN_MODEL_PROJECTION',
              calibration_source: 'NFL_INDEPENDENT_PREDICTION_ACCURACY_VALIDATION_2025_V1',
              not_over_under_probability: true,
              current_season_calibration_verified: false,
            },
            receptions: {
              probability_within_window_if_plays: 0.48,
              window_plus_or_minus: 1,
              historical_validation_n_in_bin: 310,
              metric: 'PROB_ACTUAL_WITHIN_ERROR_WINDOW_OF_OWN_MODEL_PROJECTION',
              calibration_source: 'NFL_INDEPENDENT_PREDICTION_ACCURACY_VALIDATION_2025_V1',
              not_over_under_probability: true,
              current_season_calibration_verified: false,
            },
          },
        },
        {
          player: 'Joe Burrow',
          player_id: '00-0036442',
          team: 'CIN',
          position: 'QB',
          reported_status: 'ACTIVE_UNVERIFIED',
          active_or_starter_certified: false,
          recent_opportunities_3g: 36.2,
          history_games: 65,
          predictions: { passing_yards: 268.0, rushing_yards: 12.0 },
          prior_recent3: { passing_yards: 274.0, rushing_yards: 14.0 },
          projection_accuracy_confidence: {
            passing_yards: {
              probability_within_window_if_plays: 0.34,
              window_plus_or_minus: 25,
              historical_validation_n_in_bin: 150,
              metric: 'PROB_ACTUAL_WITHIN_ERROR_WINDOW_OF_OWN_MODEL_PROJECTION',
              calibration_source: 'NFL_INDEPENDENT_PREDICTION_ACCURACY_VALIDATION_2025_V1',
              not_over_under_probability: true,
              current_season_calibration_verified: false,
            },
            rushing_yards: {
              probability_within_window_if_plays: 0.61,
              window_plus_or_minus: 10,
              historical_validation_n_in_bin: 120,
              metric: 'PROB_ACTUAL_WITHIN_ERROR_WINDOW_OF_OWN_MODEL_PROJECTION',
              calibration_source: 'NFL_INDEPENDENT_PREDICTION_ACCURACY_VALIDATION_2025_V1',
              not_over_under_probability: true,
              current_season_calibration_verified: false,
            },
          },
        },
      ],
      skipped_player_reasons: { INJURY_OR_INACTIVE_BLOCKED: 3 },
    },
  ],
};

async function launch(page: any, model: unknown = research) {
  await page.route('**/api/**', (route: any) =>
    route.fulfill({ json: { games: [], picks: [], research_only: true, official_bets: 0 } }),
  );
  await page.route('**/api/nfl-independent**', (route: any) =>
    route.fulfill({ json: model }),
  );
  await page.goto('/');
  await page.locator('#tab-btn-nfl').click();
  await page.getByTestId('nfl-independent-model-tab').click();
}

test('New AI NFL independent projections render on 360px mobile without horizontal overflow', async ({
  page,
}) => {
  await launch(page);
  const root = page.getByTestId('nfl-independent-live-model');
  await expect(root).toBeVisible();
  await expect(page.getByTestId('nfl-independent-model-tab')).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await expect(root.getByText('NEW AI · Independent NFL Model')).toBeVisible();
  const game = root.getByTestId('nfl-independent-game');
  await expect(game).toHaveCount(1);
  await expect(game).toContainText('NO @ CIN');
  await expect(game).toContainText("Ja'Marr Chase");
  await expect(game).toContainText('81');
  await expect(game).toContainText('6.2');
  await expect(game).toContainText('Joe Burrow');
  await expect(game).toContainText('268');
  await expect(root).toContainText('Historical closeness accuracy');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= 360)).toBe(true);
});

test('Unavailable independent NFL source fails closed without substituting old picks', async ({
  page,
}) => {
  await launch(page, {
    schema: 'NFL_INDEPENDENT_DIRECT_LIVE_PREGAME_V1',
    model_version: 'nfl-independent-direct-l1-gbdt-v1',
    status: 'SOURCE_NOT_YET_PUBLISHED',
    research_only: true,
    official_bets: 0,
    source_state: 'SOURCE_UNAVAILABLE',
    games: [],
  });
  const root = page.getByTestId('nfl-independent-live-model');
  await expect(root.getByTestId('nfl-independent-not-ready')).toContainText(
    'have not been published yet',
  );
  await expect(root.getByTestId('nfl-independent-game')).toHaveCount(0);
});
