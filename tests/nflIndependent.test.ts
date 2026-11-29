import { test } from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import NflIndependentPanel, {
  validateNflIndependentClient,
} from '../src/components/NflIndependentPanel.tsx';
import {
  createNflIndependentLoader,
  validateNflIndependentLive,
  NFL_INDEPENDENT_SCHEMA,
  NFL_INDEPENDENT_VERSION,
  NFL_INDEPENDENT_CONFIDENCE_SOURCE,
} from '../server/nflIndependent.ts';

const NOW = Date.parse('2026-11-29T17:25:00Z');

function fixture() {
  return {
    schema: NFL_INDEPENDENT_SCHEMA,
    model_version: NFL_INDEPENDENT_VERSION,
    research_only: true,
    official_bets: 0,
    no_sportsbook_probability: true,
    prospective_calibration_verified: false,
    projections_conditional_on_playing: true,
    individual_starter_certified: false,
    v2_stat_means_not_used_in_independent_model: true,
    model_2025_validation_arm: 'direct_l1_gbdt',
    source_game_history_sha256: 'a'.repeat(64),
    source_schedule_sha256: 'b'.repeat(64),
    projection_accuracy_confidence_source: NFL_INDEPENDENT_CONFIDENCE_SOURCE,
    projection_accuracy_calibration_sha256: 'c'.repeat(64),
    projection_accuracy_definition:
      'PROB_ACTUAL_WITHIN_PLUS_MINUS_OF_OWN_MODEL_PREDICTION_IF_PLAYS',
    projection_accuracy_not_a_bookmaker_hit_probability: true,
    projection_accuracy_forward_2026_calibrated: false,
    projection_accuracy_windows: {
      rushing_yards: 10,
      receiving_yards: 10,
      receptions: 1,
      passing_yards: 25,
    },
    generated_at_utc: '2026-11-29T17:24:00Z',
    source_schedule_fetched_at_utc: '2026-11-29T17:23:00Z',
    games_forecast: 1,
    players_forecast: 1,
    rows_forecast: 3,
    games: [
      {
        game_id: '401873087',
        season: 2026,
        week: 12,
        home: 'CIN',
        away: 'NO',
        kickoff_utc: '2026-11-29T18:00:00Z',
        forecast_at_utc: '2026-11-29T17:24:00Z',
        players_forecast: 1,
        rows_count: 3,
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
            predictions: {
              receiving_yards: 81.4,
              receptions: 6.2,
              rushing_yards: 0,
            },
            projection_accuracy_confidence: {
              receiving_yards: {
                probability_within_window_if_plays: 0.42,
                window_plus_or_minus: 10,
                historical_validation_n_in_bin: 320,
                metric:
                  'PROB_ACTUAL_WITHIN_ERROR_WINDOW_OF_OWN_MODEL_PROJECTION',
                calibration_source: NFL_INDEPENDENT_CONFIDENCE_SOURCE,
                not_over_under_probability: true,
                current_season_calibration_verified: false,
              },
              receptions: {
                probability_within_window_if_plays: 0.48,
                window_plus_or_minus: 1,
                historical_validation_n_in_bin: 310,
                metric:
                  'PROB_ACTUAL_WITHIN_ERROR_WINDOW_OF_OWN_MODEL_PROJECTION',
                calibration_source: NFL_INDEPENDENT_CONFIDENCE_SOURCE,
                not_over_under_probability: true,
                current_season_calibration_verified: false,
              },
              rushing_yards: {
                probability_within_window_if_plays: 0.55,
                window_plus_or_minus: 10,
                historical_validation_n_in_bin: 150,
                metric:
                  'PROB_ACTUAL_WITHIN_ERROR_WINDOW_OF_OWN_MODEL_PROJECTION',
                calibration_source: NFL_INDEPENDENT_CONFIDENCE_SOURCE,
                not_over_under_probability: true,
                current_season_calibration_verified: false,
              },
            },
          },
        ],
      },
    ],
  };
}

test('Independent NFL 4-market numerical live artifact validates cleanly', () => {
  const d = validateNflIndependentLive(fixture(), NOW);
  assert.equal(d.games[0].players[0].predictions.receiving_yards, 81.4);
  assert.equal(d.official_bets, 0);
});

test('Rejects V2 spoofing, Out players, NaN numbers, and post-kickoff regeneration', () => {
  const f = fixture();
  assert.throws(
    () => validateNflIndependentLive({ ...f, model_version: 'v2_context' }, NOW),
    /RESEARCH_INTEGRITY/,
  );
  assert.throws(
    () => validateNflIndependentLive({ ...f, official_bets: 1 }, NOW),
    /RESEARCH_INTEGRITY/,
  );

  const started = fixture();
  started.games[0].kickoff_utc = '2026-11-29T17:15:00Z';
  assert.throws(() => validateNflIndependentLive(started, NOW), /AFTER_KICKOFF/);

  const outPlayer = fixture();
  outPlayer.games[0].players[0].reported_status = 'Out';
  assert.throws(
    () => validateNflIndependentLive(outPlayer, NOW),
    /UNSAFE_PLAYER/,
  );

  const cert = fixture();
  (cert.games[0].players[0] as any).active_or_starter_certified = true;
  assert.throws(() => validateNflIndependentLive(cert, NOW), /UNSAFE_PLAYER/);

  const nanRow = fixture();
  nanRow.games[0].players[0].predictions.receiving_yards = NaN;
  assert.throws(() => validateNflIndependentLive(nanRow, NOW), /INVALID_NUMERIC/);
});

test('Rejects stale, backdated, or future-dated sources', () => {
  const f = fixture();
  assert.throws(
    () =>
      validateNflIndependentLive(
        { ...f, generated_at_utc: '2026-11-25T10:00:00Z' },
        NOW,
      ),
    /STALE_OR_FUTURE/,
  );
  assert.throws(
    () =>
      validateNflIndependentLive(
        { ...f, generated_at_utc: '2026-11-29T17:30:00Z' },
        NOW,
      ),
    /STALE_OR_FUTURE/,
  );
});

test('Remote research artifact is fetched and cached without overpolling GitHub', async () => {
  const f = fixture();
  let calls = 0;
  const get = async () => {
    calls++;
    return new Response(JSON.stringify(f), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
  };
  const load = createNflIndependentLoader(get);
  const a = await load(NOW);
  assert.equal(a.games.length, 1);
  assert.equal(a.games[0].players[0].predictions.receiving_yards, 81.4);
  const b = await load(NOW + 1000);
  assert.equal(b.games.length, 1);
  assert.equal(calls, 1);
});

test('Never accepts fabricated confidence or changed tolerance windows', () => {
  const wrong = fixture();
  wrong.projection_accuracy_forward_2026_calibrated = true;
  assert.throws(
    () => validateNflIndependentLive(wrong, NOW),
    /FAKE_MODEL_ACCURACY_CONFIDENCE/,
  );

  const tamperedWindow = fixture();
  tamperedWindow.games[0].players[0].projection_accuracy_confidence.receiving_yards.window_plus_or_minus = 50;
  assert.throws(
    () => validateNflIndependentLive(tamperedWindow, NOW),
    /INVALID_PROJECTION_ACCURACY_PERCENT/,
  );
});

test('NflIndependentPanel validates authentic payload and renders clean SSR header', () => {
  const f = {
    ...fixture(),
    source_state: 'VERIFIED_PUBLISHED_SOURCE',
    status: 'LIVE_PREGAME_RESEARCH_AVAILABLE',
  };
  assert.equal(validateNflIndependentClient(f), true);
  assert.equal(validateNflIndependentClient({ ...f, official_bets: 1 }), false);
  const html = renderToStaticMarkup(React.createElement(NflIndependentPanel, {}));
  assert.match(html, /NEW AI · Independent NFL Model/);
  assert.match(html, /Out and Doubtful players are excluded automatically/);
});

