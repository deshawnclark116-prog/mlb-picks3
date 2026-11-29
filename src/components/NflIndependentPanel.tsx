import React, { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, ChevronDown, RefreshCw } from 'lucide-react';

type Market = 'rushing_yards' | 'receiving_yards' | 'receptions' | 'passing_yards';
const MARKETS: Market[] = ['rushing_yards', 'receiving_yards', 'receptions', 'passing_yards'];
const SHORT_LABEL: Record<Market, string> = {
  rushing_yards: 'RUSH',
  receiving_yards: 'REC',
  receptions: 'CAT',
  passing_yards: 'PASS',
};
const FULL_LABEL: Record<Market, string> = {
  rushing_yards: 'Rushing Yards',
  receiving_yards: 'Receiving Yards',
  receptions: 'Receptions',
  passing_yards: 'Passing Yards',
};

type AccuracyConfidence = {
  probability_within_window_if_plays: number;
  window_plus_or_minus: number;
  historical_validation_n_in_bin: number;
  metric: 'PROB_ACTUAL_WITHIN_ERROR_WINDOW_OF_OWN_MODEL_PROJECTION';
  calibration_source: string;
  not_over_under_probability: true;
  current_season_calibration_verified: false;
};

type Player = {
  player: string;
  player_id: string;
  team: string;
  position: string;
  reported_status: string;
  active_or_starter_certified: false;
  recent_opportunities_3g: number;
  history_games: number;
  predictions: Partial<Record<Market, number>>;
  prior_recent3?: Partial<Record<Market, number>>;
  projection_accuracy_confidence?: Partial<Record<Market, AccuracyConfidence>>;
};

type Game = {
  game_id: string;
  season: number;
  week: number;
  home: string;
  away: string;
  home_name?: string;
  away_name?: string;
  kickoff_utc: string;
  forecast_at_utc: string;
  spread_line?: number | null;
  total_line?: number | null;
  players: Player[];
  players_forecast: number;
  rows_count: number;
  skipped_player_reasons: Record<string, number>;
};

type Document = {
  schema: string;
  model_version: string;
  status: string;
  season?: number;
  week?: number;
  generated_at_utc?: string;
  trained_through_season_week?: string | null;
  historical_completed_games_used?: number;
  games: Game[];
  games_forecast: number;
  players_forecast?: number;
  rows_forecast?: number;
  source_state: string;
  source_error?: string | null;
  research_only: true;
  official_bets: 0;
  prospective_calibration_verified?: false;
  projection_accuracy_confidence_source?: string | null;
  projection_accuracy_windows?: Partial<Record<Market, number>>;
};

const etDayKey = (iso: string) =>
  new Intl.DateTimeFormat('en-CA', {
    timeZone: 'America/New_York',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date(iso));

const etTimeLabel = (iso: string) =>
  new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/New_York',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(iso)) + ' ET';

const fmtStat = (n: number | undefined, market: Market) => {
  if (typeof n !== 'number' || !Number.isFinite(n)) return '—';
  return market === 'receptions' ? n.toFixed(1) : Math.round(n).toString();
};

const safeConfidenceProb = (c: AccuracyConfidence | undefined) =>
  c &&
  c.metric === 'PROB_ACTUAL_WITHIN_ERROR_WINDOW_OF_OWN_MODEL_PROJECTION' &&
  c.not_over_under_probability === true &&
  c.current_season_calibration_verified === false &&
  Number.isFinite(c.probability_within_window_if_plays) &&
  c.probability_within_window_if_plays >= 0 &&
  c.probability_within_window_if_plays <= 1 &&
  Number.isFinite(c.window_plus_or_minus) &&
  c.window_plus_or_minus > 0 &&
  Number.isInteger(c.historical_validation_n_in_bin) &&
  c.historical_validation_n_in_bin >= 30
    ? c.probability_within_window_if_plays
    : null;

const fmtPct = (p: number) => `${Math.round(p * 100)}%`;

export function validateNflIndependentClient(data: any): data is Document {
  if (
    !data ||
    data.schema !== 'NFL_INDEPENDENT_DIRECT_LIVE_PREGAME_V1' ||
    data.research_only !== true ||
    data.official_bets !== 0 ||
    !Array.isArray(data.games) ||
    typeof data.source_state !== 'string'
  ) {
    return false;
  }
  if (
    data.games.length &&
    (data.prospective_calibration_verified !== false ||
      data.model_version !== 'nfl-independent-direct-l1-gbdt-v1')
  ) {
    return false;
  }
  return data.games.every(
    (g: any) =>
      typeof g.game_id === 'string' &&
      Number.isFinite(Date.parse(g.kickoff_utc)) &&
      Array.isArray(g.players) &&
      g.players.every(
        (p: any) =>
          p.player &&
          p.player_id &&
          p.active_or_starter_certified === false &&
          p.predictions &&
          MARKETS.some((m) => Number.isFinite(p.predictions[m])),
      ),
  );
}

export default function NflIndependentPanel({ search = '' }: { search?: string }) {
  const [data, setData] = useState<Document | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [day, setDay] = useState('ALL');
  const [marketFilter, setMarketFilter] = useState<'ALL' | Market>('ALL');
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [showAll, setShowAll] = useState<Record<string, boolean>>({});

  const load = async () => {
    setLoading(true);
    try {
      const r = await fetch('/api/nfl-independent?t=' + Date.now(), { cache: 'no-store' });
      const j = await r.json();
      if (!r.ok || !validateNflIndependentClient(j)) {
        throw new Error(j.error || 'Independent NFL forecast feed failed validation.');
      }
      setData(j);
      setError('');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setData(null);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 120_000);
    return () => clearInterval(timer);
  }, []);

  const dates = useMemo(
    () => [...new Set((data?.games || []).map((g) => etDayKey(g.kickoff_utc)))].sort(),
    [data],
  );

  const visibleGames = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (data?.games || [])
      .map((g) => {
        const players = g.players.filter((p) => {
          const marketOk = marketFilter === 'ALL' || p.predictions[marketFilter] !== undefined;
          const queryOk =
            !q ||
            `${g.away} ${g.home} ${g.away_name || ''} ${g.home_name || ''} ${p.player} ${p.team} ${p.position}`
              .toLowerCase()
              .includes(q);
          return marketOk && queryOk;
        });
        return { ...g, shownPlayers: players };
      })
      .filter((g) => {
        const dKey = etDayKey(g.kickoff_utc);
        const dayOk = day === 'ALL' || dKey === day;
        return dayOk && (g.shownPlayers.length > 0 || (!q && marketFilter === 'ALL'));
      })
      .sort((a, b) => a.kickoff_utc.localeCompare(b.kickoff_utc));
  }, [data, day, marketFilter, search]);

  return (
    <section data-testid="nfl-independent-live-model" className="mt-3 space-y-3">
      <div className="rounded-xl border border-[#79FF48]/35 bg-[#102018] p-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h2 className="text-sm font-bold text-[#79FF48]">NEW AI · Independent NFL Model</h2>
            <p className="mt-1 text-xs leading-relaxed text-gray-300">
              Learned directly from 8 seasons of prior completed NFL games, snaps, matchup defense, Vegas totals, and live pregame injury reports. Out and Doubtful players are excluded automatically.
            </p>
          </div>
          <button
            type="button"
            aria-label="Refresh independent NFL forecasts"
            onClick={() => void load()}
            className="flex min-h-10 min-w-10 shrink-0 items-center justify-center rounded-lg border border-[#79FF48]/40 text-[#79FF48]"
          >
            <RefreshCw size={17} className={loading ? 'animate-spin' : ''} />
          </button>
        </div>
        <p className="mt-2 text-[11px] leading-relaxed text-amber-200">
          Historical closeness accuracy, not sportsbook Over/Under odds. Percentage = chance of finishing within ±10 rush/rec yds, ±1 catch, or ±25 pass yds of the model projection if active.
        </p>
        {data?.generated_at_utc && (
          <p className="mt-2 text-[11px] text-gray-400">
            Captured {etTimeLabel(data.generated_at_utc)} · Trained through {data.trained_through_season_week || 'prior games'} · {data.games_forecast} games · {data.rows_forecast || 0} stat forecasts
          </p>
        )}
      </div>

      {error && (
        <p role="alert" className="rounded-xl border border-red-600/60 bg-red-950/20 p-3 text-sm text-red-200">
          {error}
        </p>
      )}

      {!error && !loading && !data?.games.length && (
        <p data-testid="nfl-independent-not-ready" className="rounded-xl border border-amber-700/50 bg-[#141414] p-3 text-sm text-amber-200">
          {data?.status === 'SOURCE_NOT_YET_PUBLISHED'
            ? 'New independent NFL projections have not been generated yet.'
            : 'No upcoming pre-kickoff NFL games currently pass the schedule and roster gate.'}
        </p>
      )}

      {!!dates.length && (
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex gap-1.5 overflow-x-auto pb-0.5" role="group" aria-label="NFL game date">
            {(['ALL', ...dates] as string[]).map((d) => (
              <button
                key={d}
                type="button"
                onClick={() => setDay(d)}
                aria-pressed={day === d}
                className={`min-h-9 shrink-0 whitespace-nowrap rounded-lg border px-3 text-xs font-semibold ${
                  day === d
                    ? 'border-[#79FF48] bg-[#79FF48]/10 text-[#79FF48]'
                    : 'border-white/10 bg-[#181f22] text-gray-300'
                }`}
              >
                {d === 'ALL' ? 'All upcoming' : d.slice(5)}
              </button>
            ))}
          </div>
          <div className="flex gap-1.5 overflow-x-auto pb-0.5" role="group" aria-label="NFL stat filter">
            {(['ALL', ...MARKETS] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setMarketFilter(m)}
                aria-pressed={marketFilter === m}
                className={`min-h-9 shrink-0 whitespace-nowrap rounded-lg border px-2.5 text-[11px] font-semibold ${
                  marketFilter === m
                    ? 'border-[#79FF48] bg-[#79FF48]/10 text-[#79FF48]'
                    : 'border-white/10 bg-[#181f22] text-gray-300'
                }`}
              >
                {m === 'ALL' ? 'All stats' : SHORT_LABEL[m]}
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="space-y-3">
        {visibleGames.map((g, idx) => {
          const isExpanded = open[g.game_id] ?? idx === 0;
          const showingAll = showAll[g.game_id] ?? false;
          const playersToDisplay = showingAll ? g.shownPlayers : g.shownPlayers.slice(0, 12);

          const rankedConfidence = g.shownPlayers
            .flatMap((p) =>
              MARKETS.flatMap((m) => {
                if (marketFilter !== 'ALL' && m !== marketFilter) return [];
                const conf = p.projection_accuracy_confidence?.[m];
                const prob = safeConfidenceProb(conf);
                const val = p.predictions[m];
                if (prob === null || val === undefined) return [];
                // Skip near-zero projections from top-accuracy highlights
                if (val < 2 * conf!.window_plus_or_minus) return [];
                return [{ p, m, prob, val, window: conf!.window_plus_or_minus }];
              }),
            )
            .sort((a, b) => b.prob - a.prob || b.val - a.val)
            .slice(0, 5);

          return (
            <article
              key={g.game_id}
              data-testid="nfl-independent-game"
              className="min-w-0 overflow-hidden rounded-xl border border-white/10 bg-[#14191c]"
            >
              <button
                type="button"
                onClick={() => setOpen((prev) => ({ ...prev, [g.game_id]: !isExpanded }))}
                aria-expanded={isExpanded}
                className="flex min-h-16 w-full items-center justify-between gap-3 p-3 text-left"
              >
                <div className="min-w-0">
                  <div className="truncate text-sm font-bold text-white">
                    {g.away} @ {g.home}
                  </div>
                  <div className="mt-0.5 text-[11px] text-gray-400">
                    {etTimeLabel(g.kickoff_utc)} · {g.shownPlayers.length} players · {g.rows_count} projections
                    {g.total_line ? ` · O/U ${g.total_line}` : ''}
                  </div>
                </div>
                <ChevronDown
                  size={18}
                  className={`shrink-0 text-[#79FF48] transition-transform ${isExpanded ? 'rotate-180' : ''}`}
                />
              </button>

              {isExpanded && (
                <div className="border-t border-white/10 p-3">
                  {rankedConfidence.length > 0 && (
                    <div className="mb-3 rounded-lg bg-[#0d1214] p-2.5">
                      <p className="text-[11px] font-bold text-[#79FF48]">
                        Highest projected accuracy (within window if active)
                      </p>
                      <div className="mt-1.5 space-y-1">
                        {rankedConfidence.map((r, i) => (
                          <div
                            key={`${r.p.player_id}-${r.m}`}
                            className="flex items-center justify-between gap-2 text-xs"
                          >
                            <span className="min-w-0 truncate text-gray-200">
                              {i + 1}. {r.p.player} · {r.p.team} · {FULL_LABEL[r.m]} {fmtStat(r.val, r.m)} (±{r.window})
                            </span>
                            <strong className="shrink-0 tabular-nums text-[#79FF48]">
                              {fmtPct(r.prob)}
                            </strong>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  <div className="grid grid-cols-[minmax(0,1fr)_2.5rem_2.5rem_2.3rem_2.5rem] gap-1.5 px-1.5 text-[10px] font-semibold uppercase tracking-wide text-gray-400">
                    <span>Player</span>
                    {MARKETS.map((m) => (
                      <span key={m} className="text-right">
                        {SHORT_LABEL[m]}
                      </span>
                    ))}
                  </div>

                  <div className="mt-1.5 divide-y divide-white/5">
                    {playersToDisplay.map((p) => (
                      <div
                        key={`${p.team}|${p.player_id}`}
                        className="grid grid-cols-[minmax(0,1fr)_2.5rem_2.5rem_2.3rem_2.5rem] items-center gap-1.5 px-1.5 py-2"
                      >
                        <div className="min-w-0">
                          <p className="truncate text-xs font-semibold text-white" title={p.player}>
                            {p.player}
                          </p>
                          <p className="truncate text-[10px] text-gray-400">
                            {p.team} · {p.position} · {p.recent_opportunities_3g.toFixed(1)} opp/g
                            {p.reported_status !== 'ACTIVE_UNVERIFIED' ? ` · ${p.reported_status}` : ''}
                          </p>
                        </div>

                        {MARKETS.map((m) => {
                          const val = p.predictions[m];
                          const confP = safeConfidenceProb(p.projection_accuracy_confidence?.[m]);
                          const recent = p.prior_recent3?.[m];
                          return (
                            <div
                              key={m}
                              className="flex flex-col items-end text-right tabular-nums"
                              title={
                                recent !== undefined
                                  ? `Model: ${fmtStat(val, m)} · Recent 3g avg: ${recent}`
                                  : undefined
                              }
                            >
                              <span
                                className={`text-[12px] font-bold ${
                                  val !== undefined ? 'text-[#79FF48]' : 'text-gray-600'
                                }`}
                              >
                                {fmtStat(val, m)}
                              </span>
                              <span className="text-[10px] text-gray-400">
                                {confP !== null ? fmtPct(confP) : ''}
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    ))}
                  </div>

                  {g.shownPlayers.length > 12 && (
                    <button
                      type="button"
                      onClick={() =>
                        setShowAll((prev) => ({ ...prev, [g.game_id]: !showingAll }))
                      }
                      className="mt-2 min-h-10 w-full rounded-lg border border-[#79FF48]/30 text-xs font-semibold text-[#79FF48]"
                    >
                      {showingAll
                        ? 'Show top 12'
                        : `Show all ${g.shownPlayers.length} players`}
                    </button>
                  )}

                  {(g.skipped_player_reasons?.INJURY_OR_INACTIVE_BLOCKED || 0) > 0 && (
                    <p className="mt-2 text-[10px] text-gray-500">
                      {g.skipped_player_reasons.INJURY_OR_INACTIVE_BLOCKED} Out/Doubtful/IR roster players excluded from forecasts.
                    </p>
                  )}
                </div>
              )}
            </article>
          );
        })}
      </div>

      {data && !!visibleGames.length && (
        <div className="flex items-start gap-2 text-[11px] text-gray-400">
          <AlertTriangle size={14} className="mt-0.5 shrink-0 text-amber-300" />
          <span>
            Median yardage &amp; reception projections assume the player suits up and plays. Always check final Sunday inactive lists 90 minutes before kickoff.
          </span>
        </div>
      )}
    </section>
  );
}
