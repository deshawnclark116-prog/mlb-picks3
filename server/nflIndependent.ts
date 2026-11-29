/** Independent NFL no-hindsight pregame numerical projections loader & validator.
 * Never substitutes frozen V2/T24/T90 numbers or fabricates sportsbook edges.
 * Reads the source-published JSON (or validated local generated artifact),
 * rejecting any stale, future-dated, or post-kickoff regenerated data.
 */
import { readFileSync } from 'node:fs';
import path from 'node:path';
import type { Request, Response as ExpressResponse } from 'express';

export const NFL_INDEPENDENT_SCHEMA = 'NFL_INDEPENDENT_DIRECT_LIVE_PREGAME_V1';
export const NFL_INDEPENDENT_VERSION = 'nfl-independent-direct-l1-gbdt-v1';
export const NFL_INDEPENDENT_CONFIDENCE_SOURCE =
  'NFL_INDEPENDENT_PREDICTION_ACCURACY_VALIDATION_2025_V1';
export const NFL_INDEPENDENT_PUBLIC_URL =
  'https://raw.githubusercontent.com/deshawnclark116-prog/mlb-picks3/main/docs/nfl_independent_live/latest.json';

const MAX_BYTES = 3_000_000;
const MAX_AGE_MS = 72 * 3600_000;
const POLL_MS = 90_000;
const MARKETS = [
  'rushing_yards',
  'receiving_yards',
  'receptions',
  'passing_yards',
] as const;

export type NflIndependentMarket = (typeof MARKETS)[number];
export type NflIndependentSourceGetter = (
  url: string,
  init: RequestInit,
) => Promise<Response>;

const isSha = (s: unknown) => typeof s === 'string' && /^[a-f0-9]{64}$/.test(s);
const BLOCKED_STATUSES = new Set([
  'OUT',
  'DOUBTFUL',
  'INACTIVE',
  'IR',
  'PUP',
  'SUSPENDED',
  'NFI',
]);

function parseUtcMs(s: unknown): number {
  if (typeof s !== 'string') throw Error('NFL_INDEPENDENT_MISSING_SOURCE_TIME');
  const d = Date.parse(s);
  if (!Number.isFinite(d)) throw Error('NFL_INDEPENDENT_UNTIMED');
  return d;
}

export function validateNflIndependentLive(doc: unknown, now: number) {
  const x = doc as Record<string, any>;
  if (
    !x ||
    x.schema !== NFL_INDEPENDENT_SCHEMA ||
    x.model_version !== NFL_INDEPENDENT_VERSION ||
    x.research_only !== true ||
    x.official_bets !== 0 ||
    x.prospective_calibration_verified !== false ||
    x.no_sportsbook_probability !== true ||
    x.projections_conditional_on_playing !== true ||
    x.individual_starter_certified !== false ||
    x.v2_stat_means_not_used_in_independent_model !== true ||
    x.model_2025_validation_arm !== 'direct_l1_gbdt' ||
    !isSha(x.source_game_history_sha256) ||
    !isSha(x.source_schedule_sha256) ||
    !Array.isArray(x.games)
  ) {
    throw Error('NFL_INDEPENDENT_RESEARCH_INTEGRITY_FAILED');
  }

  const created = parseUtcMs(x.generated_at_utc);
  const scheduleAt = parseUtcMs(x.source_schedule_fetched_at_utc);
  if (
    created > now + 60_000 ||
    scheduleAt > created + 60_000 ||
    created - scheduleAt > MAX_AGE_MS ||
    now - created > MAX_AGE_MS
  ) {
    throw Error('NFL_INDEPENDENT_STALE_OR_FUTURE_SOURCE');
  }

  const confidencePresent = x.projection_accuracy_confidence_source != null;
  if (confidencePresent) {
    if (
      x.projection_accuracy_confidence_source !==
        NFL_INDEPENDENT_CONFIDENCE_SOURCE ||
      x.projection_accuracy_definition !==
        'PROB_ACTUAL_WITHIN_PLUS_MINUS_OF_OWN_MODEL_PREDICTION_IF_PLAYS' ||
      x.projection_accuracy_not_a_bookmaker_hit_probability !== true ||
      x.projection_accuracy_forward_2026_calibrated !== false ||
      !isSha(x.projection_accuracy_calibration_sha256) ||
      !x.projection_accuracy_windows ||
      x.projection_accuracy_windows.rushing_yards !== 10 ||
      x.projection_accuracy_windows.receiving_yards !== 10 ||
      x.projection_accuracy_windows.receptions !== 1 ||
      x.projection_accuracy_windows.passing_yards !== 25
    ) {
      throw Error('NFL_INDEPENDENT_FAKE_MODEL_ACCURACY_CONFIDENCE');
    }
  }

  if (x.games.length !== x.games_forecast) {
    throw Error('NFL_INDEPENDENT_GAME_COUNT_MISMATCH');
  }

  const gameIds = new Set<string>();
  let rows = 0;
  let players = 0;

  for (const g of x.games) {
    if (
      typeof g.game_id !== 'string' ||
      !g.game_id ||
      gameIds.has(g.game_id) ||
      typeof g.home !== 'string' ||
      typeof g.away !== 'string' ||
      !Array.isArray(g.players) ||
      g.forecast_at_utc !== x.generated_at_utc
    ) {
      throw Error('NFL_INDEPENDENT_INVALID_PREGAME_GAME');
    }
    gameIds.add(g.game_id);

    const kickoff = parseUtcMs(g.kickoff_utc);
    if (kickoff <= created + 60_000) {
      throw Error('NFL_INDEPENDENT_FORECAST_AFTER_KICKOFF');
    }
    if (g.players.length !== g.players_forecast) {
      throw Error('NFL_INDEPENDENT_PLAYERS_COUNT_INVALID');
    }

    const seenPlayers = new Set<string>();
    for (const p of g.players) {
      const k = String(p.team) + '|' + String(p.player_id);
      const status = String(p.reported_status || '').toUpperCase();
      if (
        seenPlayers.has(k) ||
        !p.player ||
        !p.player_id ||
        !p.team ||
        BLOCKED_STATUSES.has(status) ||
        p.active_or_starter_certified !== false
      ) {
        throw Error('NFL_INDEPENDENT_UNSAFE_PLAYER_SELECTION');
      }
      seenPlayers.add(k);
      players++;

      for (const m of MARKETS) {
        const v = p.predictions?.[m];
        if (v === undefined) continue;
        const maxBound = m === 'passing_yards' ? 600 : m === 'receptions' ? 25 : 350;
        if (!Number.isFinite(v) || v < 0 || v > maxBound) {
          throw Error('NFL_INDEPENDENT_INVALID_NUMERIC_FORECAST');
        }
        rows++;
        if (confidencePresent) {
          const c = p.projection_accuracy_confidence?.[m];
          if (
            !c ||
            c.metric !==
              'PROB_ACTUAL_WITHIN_ERROR_WINDOW_OF_OWN_MODEL_PROJECTION' ||
            c.calibration_source !== x.projection_accuracy_confidence_source ||
            c.current_season_calibration_verified !== false ||
            c.not_over_under_probability !== true ||
            c.window_plus_or_minus !== x.projection_accuracy_windows[m] ||
            !Number.isFinite(c.probability_within_window_if_plays) ||
            c.probability_within_window_if_plays < 0 ||
            c.probability_within_window_if_plays > 1 ||
            !Number.isInteger(c.historical_validation_n_in_bin) ||
            c.historical_validation_n_in_bin < 30
          ) {
            throw Error('NFL_INDEPENDENT_INVALID_PROJECTION_ACCURACY_PERCENT');
          }
        }
      }
    }

    const expectedRows = g.players.reduce(
      (n: number, p: any) =>
        n + MARKETS.filter((m) => p.predictions?.[m] !== undefined).length,
      0,
    );
    if (g.rows_count !== expectedRows) {
      throw Error('NFL_INDEPENDENT_PROJECTIONS_COUNT_INVALID');
    }
  }

  if (x.rows_forecast !== rows || x.players_forecast !== players) {
    throw Error('NFL_INDEPENDENT_GLOBAL_COUNTS_INVALID');
  }

  return x;
}

async function bounded(resp: Response) {
  if (!resp.ok) throw Error('NFL_INDEPENDENT_REMOTE_HTTP_' + resp.status);
  const size = Number(resp.headers.get('content-length') || 0);
  if (size > MAX_BYTES) throw Error('NFL_INDEPENDENT_EXCESSIVE_SOURCE_SIZE');
  const raw = await resp.text();
  if (!raw || raw.length > MAX_BYTES) {
    throw Error('NFL_INDEPENDENT_INCOMPLETE_SOURCE');
  }
  return JSON.parse(raw) as unknown;
}

export function createNflIndependentLoader(
  get: NflIndependentSourceGetter = fetch,
) {
  let lastAt = 0;
  let cached: any | null = null;
  let lastError: string | null = null;
  let active: Promise<void> | null = null;

  async function update(now: number) {
    if (lastAt && now - lastAt < POLL_MS) return;
    if (active) return active;
    active = (async () => {
      lastAt = now;
      // Prefer local validated artifact if fresher than cached remote or when remote unavailable
      let localDoc: any | null = null;
      try {
        const file = path.resolve(
          process.cwd(),
          'docs',
          'nfl_independent_live',
          'latest.json',
        );
        localDoc = validateNflIndependentLive(
          JSON.parse(readFileSync(file, 'utf8')),
          now,
        );
      } catch {
        localDoc = null;
      }

      try {
        const url =
          NFL_INDEPENDENT_PUBLIC_URL + '?nocache=' + Math.floor(now / POLL_MS);
        const resp = await get(url, {
          signal: AbortSignal.timeout(10000),
          cache: 'no-store',
          headers: { Accept: 'application/json' },
        });
        const remoteDoc = validateNflIndependentLive(await bounded(resp), now);
        if (
          localDoc &&
          Date.parse(localDoc.generated_at_utc) >
            Date.parse(remoteDoc.generated_at_utc)
        ) {
          cached = localDoc;
          lastError = null;
        } else {
          cached = remoteDoc;
          lastError = null;
        }
      } catch (e) {
        lastError = e instanceof Error ? e.message : String(e);
        if (localDoc) {
          cached = localDoc;
        } else if (!cached) {
          cached = null;
        }
      }
    })();
    try {
      await active;
    } finally {
      active = null;
    }
  }

  return async (now = Date.now()) => {
    if (!Number.isFinite(now)) throw Error('NFL_INDEPENDENT_INVALID_NOW');
    await update(now);
    if (!cached) {
      return {
        schema: NFL_INDEPENDENT_SCHEMA,
        status: 'SOURCE_NOT_YET_PUBLISHED',
        research_only: true,
        official_bets: 0,
        model_version: NFL_INDEPENDENT_VERSION,
        games: [],
        games_forecast: 0,
        source_state: 'SOURCE_UNAVAILABLE',
        source_error: lastError,
      };
    }
    try {
      validateNflIndependentLive(cached, now);
    } catch {
      return {
        schema: NFL_INDEPENDENT_SCHEMA,
        status: 'STALE_SOURCE_REJECTED',
        research_only: true,
        official_bets: 0,
        model_version: NFL_INDEPENDENT_VERSION,
        games: [],
        games_forecast: 0,
        source_state: 'SOURCE_UNAVAILABLE',
        source_error: lastError || 'NFL_INDEPENDENT_CACHED_SOURCE_STALE',
      };
    }
    return {
      ...cached,
      source_state: lastError
        ? 'VALIDATED_LOCAL_OR_RECENT_SOURCE'
        : 'VERIFIED_PUBLISHED_SOURCE',
      source_error: lastError,
      games: cached.games.filter((g: any) => {
        const kickoff = Date.parse(g.kickoff_utc);
        return kickoff > now - 3.5 * 3600_000;
      }),
    };
  };
}

export const loadNflIndependent = createNflIndependentLoader();

export function nflIndependentHandler() {
  return async (_req: Request, res: ExpressResponse) => {
    try {
      res.setHeader('Cache-Control', 'no-store');
      res.json(await loadNflIndependent());
    } catch (e) {
      res.status(503).json({
        schema: NFL_INDEPENDENT_SCHEMA,
        research_only: true,
        official_bets: 0,
        error: e instanceof Error ? e.message : 'NFL_INDEPENDENT_FETCH_FAILED',
        games: [],
      });
    }
  };
}
