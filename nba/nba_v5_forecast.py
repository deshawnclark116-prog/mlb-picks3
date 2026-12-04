#!/usr/bin/env python3
"""NBA V5 native forecasts: the full-game simulation, run for tonight's games.

Who is playing comes from the V3 file for the same games (same roster and injury sources): OUT players are removed and
their minutes and shots go to the teammates who actually take them; everyone else plays with the probability V3 assigns.
Each game is simulated thousands of times as one connected event (rotations, fouls, pace, shot spots, rebounds, assists,
steals, blocks, turnovers, late-game fouling, overtime). Projections and percentages are CONDITIONAL ON PLAYING (taken
from the simulated games in which the player plays); p_active carries the chance he plays.

Beyond the projection every row says how likely the player is to start and to be on the floor to close, his minutes
range, and which teammates' availability would change the projection most (re-simulated with that teammate out).
Nothing from after tip-off is used. No sportsbook input. Shadow only.

Usage: python -m nba.nba_v5_forecast --games g.jsonl[.gz] --pbp p.jsonl --v3 latest.json --out v5.json [--sims 10000]
"""
from __future__ import annotations
import argparse
import datetime as dt
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np

from nba import nba_v4_backtest as v4
from nba import nba_v5_backtest as b5
from nba import nba_v5_context as ctxm
from nba import nba_v5_availability as avm
from nba import nba_v5_learn as learnm
from nba.nba_v5_rank import MARKET_ORDER, MEANINGFUL_MIN, rank_for_screen, reach_prob, whole
from nba.nba_v5_role_change import detect_role_change
from nba.nba_v5_archetypes import player_archetype
from nba.nba_v5_external_source import read_source
from nba.nba_v5_tracking_opportunities import audit_and_apply as apply_tracking_opportunities
from nba.nba_v5_pregame_certified import load_many as load_pregame_many, apply_confirmed
from nba.nba_v5_uncertainty import forecast_uncertainty, reach_with_dnp
from nba.nba_v5_roster_integrity import audit_team as audit_rotation_coverage
from nba.nba_v5_rotation_attribution import load_past_team_games, _timestamp as dated_eastern
from nba.nba_v5_recency_pplay import estimate_unlisted
from nba.nba_v5_sim import League, league_from, simulate_game, MARKETS

VERSION = "nba-v5-native-possession-simulation-20261109"
# All published V5 full-game projections share at least this many joint worlds.
MIN_PRODUCTION_SIMS = 10_000
CDF_MAX = {"points": 90, "rebounds": 45, "assists": 35, "three_pointers_made": 17, "steals": 12, "blocks": 12, "turnovers": 15}
SENS_MIN_SHARE = 0.08                    # a projection "depends on" a teammate if it moves by 8% or more


def trim_lattice(r):
    """Drop the run of trailing 1.0 values: beyond the lattice the chance of reaching a number is 0, which readers already assume."""
    lat = r.get("cdf_lattice")
    if not lat:
        return
    c = lat["cdf"]
    n = len(c)
    while n > 2 and c[n - 2] >= 0.9999:
        n -= 1
    lat["cdf"] = c[:n]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def empirical_lattice(samples: np.ndarray, top: int):
    ks = np.arange(0, top + 1)
    c = np.array([(samples <= k).mean() for k in ks])
    c[-1] = 1.0
    return [round(float(x), 4) for x in c]


def quant(samples, q):
    return float(np.quantile(samples, q, method="lower"))


def pseudo_game(g3, officially_available=None):
    """Construct tonight's players from observed source rosters, not just V3 output rows.

    The source roster is captured pretip from ESPN/NBA membership evidence.
    At least one earlier real NBA box is required for recovery; names alone
    never create player performance. Legacy V3 rows stay as compatibility input.
    """
    # A source row for a third team must never be routed to the away side.
    # This is checked before OUT/DNP filtering: corrupt input is not valid
    # evidence of either availability or player assignment.
    home_id, away_id = str(g3["home_id"]), str(g3["away_id"])
    if home_id == away_id:
        raise ValueError("NBA_V5_SAME_TEAM_ON_BOTH_SIDES")
    player_to_team = {}
    for row in g3["rows"]:
        pid, tid = str(row["player_id"]), str(row["team_id"])
        if tid not in (home_id, away_id):
            raise ValueError("NBA_V5_FOREIGN_TEAM_IN_GAME")
        if pid in player_to_team and player_to_team[pid] != tid:
            raise ValueError("NBA_V5_PLAYER_ON_BOTH_TEAMS")
        player_to_team[pid] = tid
    players = []
    seen = set()
    officially_available = set(map(str, officially_available or set()))
    excluded = {str(r["player_id"]) for r in g3["rows"]
                if (r["reported_status"] == "OUT" or r["p_active"] < 0.2)
                and str(r["player_id"]) not in officially_available}
    for r in g3["rows"]:
        # A fresh game-specific official AVAILABLE report may overturn stale
        # older ESPN OUT/low-p_active evidence. It does not invent a roster
        # member: this player must already be in the preserved V3 player rows.
        if (r["reported_status"] == "OUT" or r["p_active"] < 0.2) and str(r["player_id"]) not in officially_available:
            continue
        pid, tid = str(r["player_id"]), str(r["team_id"])
        key = (pid, tid)
        if key in seen:
            continue
        seen.add(key)
        side = "home" if tid == home_id else "away"
        players.append({"id": pid, "team": tid, "side": side,
                        "name": r["player"], "p_active": r["p_active"]})
    # Independently captured full team membership is strictly broader than
    # V3's >=5-game forecasting eligibility. Preserve V3 OUT exclusions, and
    # never infer a player with no real NBA box history to be active.
    source = g3.get("source_roster") or {}
    captured = g3.get("source_roster_snapshot_asof_utc")
    if source and captured:
        source_at = dt.datetime.fromisoformat(str(captured).replace("Z", "+00:00"))
        tip_at = dt.datetime.fromisoformat(str(g3["tipoff_utc"]).replace("Z", "+00:00"))
        if source_at.tzinfo is None or source_at >= tip_at:
            raise ValueError("NBA_V5_UNVERIFIED_AFTER_TIP_ROSTER")
        for tid in (str(g3["home_id"]), str(g3["away_id"])):
            entries = source.get(tid, [])
            if not isinstance(entries, list) or len(entries) > 30:
                raise ValueError("NBA_V5_INVALID_SOURCE_ROSTER")
            for item in entries:
                pid = str(item["player_id"])
                if (not pid.isdigit() or (pid, tid) in seen or
                    pid in excluded or int(item.get("prior_box_games", 0)) < 1 or
                    item.get("membership_source") not in
                    ("ESPN_CURRENT_ROSTER", "NBA_OFFICIAL_DAILY_PREGAME_TEAM_LIST")):
                    continue
                if pid in player_to_team and player_to_team[pid] != tid:
                    raise ValueError("NBA_V5_SOURCE_PLAYER_ON_BOTH_TEAMS")
                seen.add((pid, tid))
                player_to_team[pid] = tid
                players.append({
                    "id": pid, "team": tid,
                    "side": "home" if tid == str(g3["home_id"]) else "away",
                    "name": str(item["player"]),
                    "source_roster_recovered": True,
                    "prior_box_games_at_source": int(item["prior_box_games"]),
                    "p_active": None,
                })
    return {"home": {"id": g3["home_id"]}, "away": {"id": g3["away_id"]},
            "players": players, "officials": g3.get("officials") or []}


def choose_availability_reports(reports, now):
    """Prefer a recent, explicitly matched official status over older ESPN.

    Absence from any report is never evidence that a player is active.
    Malformed or post-as-of timestamps are ignored, not trusted.
    """
    found={}
    for e in reports:
        pid=str(e.get("player_id") or "")
        if not pid:
            continue
        src=e.get("source")
        stamp=avm.norm_status(e.get("status"))
        try:
            published=dt.datetime.fromisoformat(str(e["published_at"]).replace("Z","+00:00")) if e.get("published_at") else None
            if published is not None and (published.tzinfo is None or published>now):
                continue
        except (TypeError,ValueError):
            continue
        is_official=src=="official_nba_injury_report"
        age=(now-published).total_seconds()/3600 if published else 1e6
        fresh_official=is_official and 0<=age<=2.0
        score=(2 if fresh_official else 1 if not is_official else 0,
               published or dt.datetime.min.replace(tzinfo=dt.timezone.utc))
        cur=found.get(pid)
        if cur is None or score>cur["precedence"]:
            found[pid]={"status":stamp,"raw_status":e.get("status"),
                       "body":e.get("location") or e.get("body_part"),
                       "source":src,"published_at":e.get("published_at"),
                       "precedence":score,"fresh_official":fresh_official}
    return found


def team_sensitivity(th, ta, L, tables, ctx, base_means, S, pace, seed, side, top_k=3, features=None):
    """Re-simulate with each of the team's top-usage players out; report who moves and by how much."""
    out = {}
    team = th if side == "home" else ta
    usage = [x["rate"]["fga"] + 0.44 * x["rate"]["fta"] + x["rate"]["tov"] for x in team.prof]
    order = np.argsort(-np.array(usage) * np.array([min(1.0, p) for p in team.p_play]))[:top_k]
    for k in order:
        pp = team.p_play.copy()
        pp[k] = 0.0
        alt = type(team)(**{**team.__dict__, "p_play": pp})
        h, a = (alt, ta) if side == "home" else (th, alt)
        sim = simulate_game(h, a, L, tables, S=max(800, S // 3), pace=pace, seed=seed + 17 + int(k), ctx=ctx, features=features)
        for j, pid in enumerate(team.ids):
            if j == k:
                continue
            for m, key in MARKETS.items():
                av = sim["home" if side == "home" else "away"]["min"][:, j] > 0
                if av.sum() < 100:
                    continue
                alt_mean = float(sim["home" if side == "home" else "away"][key][av, j].mean())
                base = base_means.get((pid, m))
                if base is None:
                    continue
                if base > 0 and abs(alt_mean - base) / max(base, 1e-6) >= SENS_MIN_SHARE and abs(alt_mean - base) >= 0.4:
                    out.setdefault((pid, m), []).append({"if_out": team.ids[k], "projection_if_out": round(alt_mean, 2),
                                                          "change": round(alt_mean - base, 2)})
    return out



def optional_dependency_sensitivity(enabled, th, ta, L, tables, ctx,
                                    base_means, S, pace, seed, features=None):
    """Optional post-simulation what-if research; never needed for main P(hit).

    Crucially, the mandatory 10,000-world full-game simulation happens
    separately before this function. When disabled, this does not call the
    expensive six additional 3,333-world replays.
    """
    if not enabled:
        return {}
    extra = {}
    for side in ("home", "away"):
        extra.update(team_sensitivity(th, ta, L, tables, ctx, base_means,
                                      S, pace, seed, side, features=features))
    return extra


def prospective_recency_pplay(old_p, report, reported_status,
                             team_history, pid, game_day_et, enable=False):
    """Freeze both play chances before simulation; only opt-in changes P(play).

    An injury report, questionable status, or verified absence is NEVER
    replaced with a generic 'played last game' rule.
    """
    old_p=float(old_p)
    if report is None and reported_status=="UNKNOWN_NOT_ACTIVE_CERTIFIED":
        proposed, reason=estimate_unlisted(old_p,team_history,pid,game_day_et)
    else:
        proposed, reason=old_p,"KEEP_OFFICIAL_OR_REPORTED_STATUS_UNCHANGED"
    receipt={
        "schema": "NBA_V5_ORIGINAL_PRETIP_PPLAY_SHADOW_V1",
        "original_P_play": round(old_p,6),
        "challenger_P_play": round(float(proposed),6),
        "change_reason":reason,
        "origin":"OBSERVED_PREVIOUS_TEAM_GAME_PARTICIPATION_ONLY",
        "promoted":bool(enable),
    }
    return float(proposed if enable else old_p), receipt



def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", action="append", required=True)
    ap.add_argument("--pbp", action="append", required=True)
    ap.add_argument("--v3", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sims", type=int, default=MIN_PRODUCTION_SIMS, help="Minimum 10,000 complete correlated game simulations per matchup")
    ap.add_argument("--compute-sensitivity", action="store_true", help="Optional six additional teammate-absence research re-simulations per game; OFF for fast pretip production")
    ap.add_argument("--calibration", default="")
    ap.add_argument("--receipt", default="", help="information receipt (nba_v5_info) with each player's reported status, body part and return date")
    ap.add_argument("--grades", default="", help="docs/nba_v5_grades/summary.json: learned chance of playing by reported status")
    ap.add_argument("--features", default="", help="docs/nba_v5_latest/features.json: which simulation pieces are switched on (only those that tested as helpful)")
    ap.add_argument("--licensed-data", action="append", default=[], help="Optional authorized tracking/play-type historical JSON; diagnostic only until paired validation")
    ap.add_argument("--pregame-evidence", action="append", default=[], help="Repeat for each independent as-of confirmed lineup/inactive/minutes source; projected lineups never override the model")
    ap.add_argument("--archive", default="", help="directory for frozen forecasts: first/<game>.json.gz (never rewritten) and last/<game>.json.gz (replaced until 15 min before tip, kept only within 4 hours of tip)")
    a = ap.parse_args()
    if a.sims < MIN_PRODUCTION_SIMS:
        ap.error(f"NBA_V5_REQUIRES_AT_LEAST_{MIN_PRODUCTION_SIMS}_COMPLETE_GAME_SIMS")
    games = v4.load(a.games)
    # Lightweight dated roster receipt for an UNPROMOTED participation trial.
    # It never reads target-date games into the pretip candidate probability.
    recency_team_history = load_past_team_games(a.games)
    pbp = b5.load_pbp(a.pbp)
    rp = b5.Replay()
    for g in games:
        rp.add(g, pbp.get(g["game_id"]))
    L = league_from(rp.lines_all, rp.team_rows)
    lg_tot = b5.league_totals(rp)
    tables = {"blow": rp.tables.blow_mult(), "foul": rp.tables.foul_mult()}
    L.zmod = b5.league_zone_stats(rp)["zmod"]
    tables["timing"] = rp.learn.timing_tables()
    tables["to_rate"], tables["post_to"] = rp.learn.timeout_tables()
    tables["possession_shape"] = rp.flow.pattern() # unpromoted, game_flow feature disabled by default
    late_tab = ctxm.late_game_ft_table([pbp[g["game_id"]] for g in games if g["game_id"] in pbp])
    le = ctxm.league_events([pbp[g["game_id"]] for g in games if g["game_id"] in pbp])
    for k_, v_ in le.items():
        setattr(L, k_, v_)
    calib = json.loads(Path(a.calibration).read_text()) if a.calibration and Path(a.calibration).exists() else {}
    v3 = json.loads(Path(a.v3).read_text())
    play_table = avm.PlayTable.from_grades(a.grades) if a.grades else avm.PlayTable()
    switches = json.loads(Path(a.features).read_text())["features"] if a.features and Path(a.features).exists() else {}
    receipts = json.loads(Path(a.receipt).read_text()) if a.receipt and Path(a.receipt).exists() else {}
    now = dt.datetime.now(dt.timezone.utc)
    pregame, pregame_audit = load_pregame_many(a.pregame_evidence, now, v3.get("games", []))
    current_roster={(str(r["team_id"]),str(r["player_id"]))
                    for g in v3.get("games",[]) for r in g.get("rows",[])}
    licensed_profiles=[]
    source_audits=[]
    data_schemas=set()
    for path in a.licensed_data:
        vals,quality=read_source(path,now,current_roster)
        if quality["dataset_schema"] in data_schemas:
            raise ValueError("NBA_V5_DUPLICATE_LICENSED_DATASET")
        data_schemas.add(quality["dataset_schema"])
        licensed_profiles.append((quality["dataset_schema"],vals))
        source_audits.append(quality)
    tracking_profiles = next((values for schema,values in licensed_profiles
                              if schema == "NBA_PLAYER_TRACKING_AGGREGATES_V1"), {})
    if switches.get("tracking_opportunity_role") and not tracking_profiles:
        raise ValueError("NBA_V5_TRACKING_ROLE_SWITCH_REQUIRES_OBSERVED_SOURCE")
    # The independent head can replace the statistical physics inputs
    # after an honest paired validation. It trains ONLY on completed games
    # strictly before the earliest slate game; no V3/V4 projections enter.
    head = None
    head_train_before = None
    head_enabled = bool(switches.get("learned_opportunity_head", False))
    empirical_enabled = bool(switches.get("empirical_game_projection", False))
    if head_enabled and empirical_enabled:
        raise ValueError("NBA_V5_CANNOT_COMBINE_COMPETING_STATISTICAL_HEADS")
    active_model_version = VERSION + (
        "-empirical-game" if empirical_enabled else
        "-supervised-opportunity" if head_enabled else "")
    if head_enabled and v3["games"]:
        from nba.nba_v5_learned_opportunity_head import OpportunityHead
        head_train_before = min(
            (dt.datetime.fromisoformat(g["tipoff_utc"]) -
             dt.timedelta(hours=5)).date() for g in v3["games"])
        head = OpportunityHead.fit_completed(games, head_train_before)
    out_games, skipped = [], []
    for g3 in v3["games"]:
        tip = dt.datetime.fromisoformat(g3["tipoff_utc"])
        if tip <= now:
            continue
        d = (tip - dt.timedelta(hours=5)).date()
        game_day_et = dated_eastern(g3["tipoff_utc"]).date()
        evidence = (receipts.get(str(g3["game_id"])) or {}).get("reports", [])
        rep_by = choose_availability_reports(evidence, now)
        certified_by_team = {str(tid): pregame.get((str(g3["game_id"]), str(tid)))
                             for tid in (g3["home_id"], g3["away_id"])}
        confirmed_starters = {str(pid) for rec in certified_by_team.values()
                              if rec and rec["lineup_state"] == "CONFIRMED"
                              for pid in rec["starters"]}
        expected_starters = {str(pid) for rec in certified_by_team.values()
                             if rec and rec["lineup_state"] != "CONFIRMED"
                             for pid in rec.get("expected_starters", [])}
        certified_inactive = {str(pid) for rec in certified_by_team.values()
                              if rec and rec["lineup_state"] == "CONFIRMED"
                              for pid in rec["inactive"]}
        official_out_now = {pid for pid, info in rep_by.items()
                            if info["fresh_official"] and info["status"] == "OUT"}
        official_available_now = {pid for pid, info in rep_by.items()
                                  if info["fresh_official"] and info["raw_status"] == "AVAILABLE"}
        if confirmed_starters & official_out_now or certified_inactive & official_available_now:
            raise ValueError("NBA_V5_CERTIFIED_LINEUP_CONFLICTS_WITH_OFFICIAL_INJURY_REPORT")
        officially_available={pid for pid,info in rep_by.items()
                              if info["fresh_official"] and info["raw_status"]=="AVAILABLE"}
        pg = pseudo_game(g3, officially_available=officially_available | confirmed_starters)
        try_cold=bool(switches.get("low_history_rotation",False))
        # Recover genuinely observed players omitted by V3's forecasting
        # eligibility and by missing historical play-by-play. No zero-game
        # invented skill profiles; the source cohort is audited separately.
        recover_source = bool(g3.get("source_roster"))
        th, ta = (b5.team_input(rp, pg, "home", d, L, lg_tot, None,
                                cold_start=try_cold, verified_roster_recovery=recover_source),
                  b5.team_input(rp, pg, "away", d, L, lg_tot, None,
                                cold_start=try_cold, verified_roster_recovery=recover_source))
        if not th or not ta:
            skipped.append(g3["game_id"])
            continue
        roster_integrity = {
            "home": audit_rotation_coverage(rp, th, pg, d),
            "away": audit_rotation_coverage(rp, ta, pg, d),
        }
        # This is QA-only; a historic core missing tonight could be a
        # legitimate injury. Never override availability or inflate chances.
        # Only histories strictly earlier than tipoff feed the role-change audit.
        # No shadow signal changes the published simulation until it passes OOS tests.
        role_audit = {pid: detect_role_change(rp.hist.get(pid, []), d)
                      for ti in (th, ta) for pid in ti.ids}
        archetypes = {pid: player_archetype(rp.hist.get(pid, []), d)
                      for ti in (th, ta) for pid in ti.ids}
        # chance each player plays: learned from graded results by reported status (and body part), not a fixed guess
        official_out={pid for pid,info in rep_by.items()
                      if info["fresh_official"] and info["status"]=="OUT"}
        pa = {}
        recency_play_trial = {}
        original_player_status={str(row["player_id"]):str(row.get("reported_status") or "")
                                for row in g3["rows"]}
        for p in pg["players"]:
            info = rep_by.get(p["id"])
            if info:
                # An official OUT designation for this precise game is an
                # observed pretip fact, not a low-probability coin flip.
                if info["fresh_official"] and info["status"]=="OUT":
                    pa[p["id"]] = 0.0
                elif info["fresh_official"] and info["raw_status"]=="AVAILABLE":
                    pa[p["id"]] = 0.995   # available is not a guarantee of actual minutes
                else:
                    pa[p["id"]] = play_table.p_play(info["status"], info["body"])
            else:                                          # not on any injury report: his own recent habit of playing, capped by the learned rate
                recent = [m for (dd, m) in rp.v4.team_rosters.get(p["team"], []) if dd < d][-20:]
                first = next((i for i, m in enumerate(recent) if p["id"] in m), None)     # games before he joined the team do not count
                span = recent[first:] if first is not None else []
                part = (sum(1 for m in span if p["id"] in m) + 3 * 0.96) / (len(span) + 3) if span else 0.96
                pa[p["id"]] = min(play_table.p_play("UNLISTED"), part)
            pa[p["id"]], recency_play_trial[str(p["id"])] = prospective_recency_pplay(
                pa[p["id"]], info,
                original_player_status.get(str(p["id"])),
                recency_team_history.get(str(p["team"]), []),
                str(p["id"]), game_day_et,
                enable=bool(switches.get("recency_play_probability", False)))
        th.p_play = np.array([pa[i] for i in th.ids])
        ta.p_play = np.array([pa[i] for i in ta.ids])
        pregame_team_effect = {}
        for team_input, team_id in ((th, g3["home_id"]), (ta, g3["away_id"])):
            record = certified_by_team[str(team_id)]
            pregame_team_effect[str(team_id)] = apply_confirmed(team_input, record)
            for pos, pid in enumerate(team_input.ids):
                pa[pid] = float(team_input.p_play[pos])
                rec = recency_play_trial.get(str(pid))
                if (rec and record and record["lineup_state"] == "CONFIRMED"
                    and (str(pid) in record["starters"] or str(pid) in record["inactive"])):
                    # The official five is higher-confidence evidence than
                    # either participation estimator. It is not an A/B test
                    # of recency if certification already fixes this player.
                    rec["original_P_play"] = round(pa[pid], 6)
                    rec["challenger_P_play"] = round(pa[pid], 6)
                    rec["change_reason"] = "OVERRIDDEN_BY_VERIFIED_LINEUP"
        # Real prior-season player tracking modifies relative opportunities
        # ONLY when a separately validated research switch is enabled.
        # The default champion is exactly unchanged. No inferred tracking.
        tracking_role_audit = {"source_status": "NOT_CONNECTED"}
        if tracking_profiles:
            th, audit_home = apply_tracking_opportunities(
                th, tracking_profiles, activate=bool(switches.get("tracking_opportunity_role", False)))
            ta, audit_away = apply_tracking_opportunities(
                ta, tracking_profiles, activate=bool(switches.get("tracking_opportunity_role", False)))
            tracking_role_audit = {"home": audit_home, "away": audit_away,
                                    "source_status": "OBSERVED_PREVIOUS_SEASON"}
        if head is not None:
            # This changes possession-owner and rebound/assist allocation
            # rates themselves, not a post-simulation V3/V4 mean blend.
            th, head_home_audit = head.apply_team(th, rp.hist, d)
            ta, head_away_audit = head.apply_team(ta, rp.hist, d)
        else:
            head_home_audit = head_away_audit = {}
        for ti_, tid_ in ((th, g3["home_id"]), (ta, g3["away_id"])):                 # teammates who tend to sit together
            ids_h, A = avm.absence_matrix(rp.v4.team_rosters.get(tid_, []), d)
            if A is not None:
                ti_.avail_corr = avm.full_corr_for(ti_.ids, ids_h, avm.correlation_from_absences(A))
        pace = b5.pace_for(rp, pg, d)
        pace = pace - le["team_or_pg"] if pace else pace
        ctx = {"ft_mult": rp.refs.crew_mult(pg["officials"]), "late_ft": late_tab}
        seed = int(g3["game_id"]) % 100003
        tables_g = dict(tables)
        tables_g["blow_team"] = {t_: rp.tables.blow_mult_team(t_) for t_ in (g3["home_id"], g3["away_id"])}
        tables_g["foul_team"] = {t_: rp.tables.foul_mult_team(t_) for t_ in (g3["home_id"], g3["away_id"])}
        # Keep the original 10,000-world connected possession engine running
        # as a separate frozen reference. The independent empirical head
        # replaces the numerical PTS/REB/AST/3PM/other distributions, NOT by
        # mixing these with V3, V4 or native V5 means.
        native_sim = simulate_game(th, ta, L, tables_g, S=a.sims, pace=pace,
                                   seed=seed, ctx=ctx, features=switches)
        if empirical_enabled:
            from nba.nba_v5_empirical_stat_engine import simulate_empirical_game
            sim = simulate_empirical_game(
                th, ta, rp.hist, d, worlds=a.sims, seed=seed,
                expected_pace=b5.pace_for(rp, pg, d),
                historic_league_pace=L.poss)
        else:
            sim = native_sim
        rows_by = {(r["player_id"], r["market"]): r for r in g3["rows"]}
        new_rows, base_means = [], {}
        side_data = {"home": (th, sim["home"], sim["avail"][0], sim["first5"][0], sim["close5"][0]),
                     "away": (ta, sim["away"], sim["avail"][1], sim["first5"][1], sim["close5"][1])}
        close_mask = sim["close_mask"]
        for side, (ti, sd, av, f5, c5) in side_data.items():
            for j, pid in enumerate(ti.ids):
                played = av[:, j] & (sd["min"][:, j] > 0)
                if played.sum() < 200:
                    continue
                for m, key in MARKETS.items():
                    base_means[(pid, m)] = float(sd[key][played, j].mean())
        sens = ({} if empirical_enabled else optional_dependency_sensitivity(
            a.compute_sensitivity, th, ta, L, tables_g, ctx,
            base_means, a.sims, pace, seed, features=switches))
        # A possession-based teammate sensitivity rerun does not quantify
        # the separate empirical prediction algorithm's dependencies.
        for side, (ti, sd, av, f5, c5) in side_data.items():
            for j, pid in enumerate(ti.ids):
                played = av[:, j] & (sd["min"][:, j] > 0)
                if played.sum() < 200:
                    continue
                p_start = float(f5[played, j].mean()) if f5 is not None else None
                cm = played & close_mask
                p_close = float(c5[cm, j].mean()) if c5 is not None and cm.sum() > 50 else None
                mins = sd["min"][played, j]
                # Preserve distinct provenance: actual native shot counts versus
                # empirical historical-attempt exposure (not a simulated integer count).
                shot_diagnostics = {"schema": "NBA_V5_SHOT_VOLUME_DIAGNOSTICS_V1", "model_effect": "NONE"}
                if "tpa" in sd:
                    shots = sd["tpa"][played, j]
                    shot_diagnostics.update({"basis": "NATIVE_SAMPLED_SHOT_EVENTS",
                        "three_attempts_mean": round(float(shots.mean()), 4),
                        "three_attempts_p10": quant(shots, .10), "three_attempts_p90": quant(shots, .90),
                        "three_attempts_zero_probability": round(float((shots == 0).mean()), 4)})
                elif "three_attempts_exposure_proxy" in sd:
                    shots = sd["three_attempts_exposure_proxy"][played, j]
                    if np.isfinite(shots).all():
                        shot_diagnostics.update({"basis": "EMPIRICAL_SAME_DRAW_SCALED_HISTORICAL_ATTEMPTS_PROXY",
                            "three_attempts_proxy_mean": round(float(shots.mean()), 4),
                            "three_attempts_proxy_p10": round(float(np.quantile(shots, .10)), 4),
                            "three_attempts_proxy_p90": round(float(np.quantile(shots, .90)), 4)})
                shot_diagnostics.setdefault("basis", "UNAVAILABLE")
                for m, key in MARKETS.items():
                    samp = sd[key][played, j]
                    tmpl = rows_by.get((pid, m)) or rows_by.get((pid, "points"))
                    if tmpl is None:
                        # Verified pretip team membership + earlier real NBA
                        # boxes may recover players with no V3 forecast row.
                        # Do not manufacture a V3 statistical prediction.
                        source_player = next(
                            (p for p in pg["players"] if str(p["id"]) == str(pid)
                             and str(p["team"]) == str(ti.team_id)
                             and p.get("source_roster_recovered")), None)
                        if source_player is None:
                            continue
                        # Recovered players have no inherited V3 row; write
                        # the same immutable game/record contract as every
                        # other player. Without these keys the frontend's
                        # strict whole-game validator rejects the ENTIRE V5
                        # release even though the new projections are valid.
                        tmpl = {
                            "game_id": str(g3["game_id"]),
                            "player_id": str(pid), "player": source_player["name"],
                            "team_id": str(ti.team_id),
                            "reported_status": "UNKNOWN_NOT_ACTIVE_CERTIFIED",
                            "p_active": float(pa.get(pid, 0.0)),
                            "calibrated_for_2026_27": False,
                            "research_only": True,
                            "not_an_official_bet": True,
                            "source_roster_recovered": True,
                            "prior_history_n": len(rp.hist[pid]),
                            "prior_box_games_at_source": source_player["prior_box_games_at_source"],
                            "unc_reasons": ["SOURCE_VERIFIED_PLAYER_WITHOUT_V3_FORECAST"],
                        }
                    lat = empirical_lattice(samp, CDF_MAX[m])
                    nr = dict(tmpl)
                    nr["p_active_v3"] = (
                        tmpl["p_active"] if not tmpl.get("source_roster_recovered") else None)
                    nr["p_active"] = round(float(pa.get(pid, tmpl["p_active"])), 4)
                    if pid in rep_by and rep_by[pid]["fresh_official"]:
                        nr["reported_status"] = rep_by[pid]["raw_status"]
                        nr["availability_source"] = "OFFICIAL_NBA_PDF"
                        nr["availability_published_at_utc"] = rep_by[pid]["published_at"]
                    nr.update({"market": m, "mean": round(float(samp.mean()), 4), "median": quant(samp, 0.5), "p10": quant(samp, 0.10),
                               "p25": quant(samp, 0.25), "p75": quant(samp, 0.75), "p90": quant(samp, 0.90),
                               "sd": round(float(samp.std()), 4), "unc": round(float(samp.std()), 4), "model_target": None,
                               "cdf_lattice": {"step": 1, "cdf": lat}, "model_version": active_model_version,
                               "mean_basis": "CONDITIONAL_ON_PLAYING", "p_start": round(p_start, 3) if p_start is not None else None,
                               "p_close": None if p_close is None else round(p_close, 3),
                               "minutes_mean": round(float(mins.mean()), 2), "role_share": round(float(mins.mean()) / 240.0, 6),
                               "minutes_p10": quant(mins, 0.10), "minutes_p90": quant(mins, 0.90),
                               "starter_evidence": ("CONFIRMED_STARTER" if str(pid) in confirmed_starters
                                   else "EXPECTED_STARTER" if (str(pid) in expected_starters
                                        and nr.get("reported_status") in ("UNKNOWN_NOT_ACTIVE_CERTIFIED", "AVAILABLE"))
                                   else "CONFIRMED_NONSTARTER" if (certified_by_team.get(str(ti.team_id)) or {}).get("lineup_state") == "CONFIRMED"
                                   else "NOT_VERIFIED"),
                               "starter_source": ((certified_by_team.get(str(ti.team_id)) or {}).get("source_provider")
                                   if (certified_by_team.get(str(ti.team_id)) or {}).get("lineup_state") == "CONFIRMED"
                                   else None),
                               "fga_mean": round(float(sd["fga"][played, j].mean()), 2), "fta_mean": round(float(sd["fta"][played, j].mean()), 2),
                               "depends_on": sens.get((pid, m), [])[:3],
                               "archetype": archetypes[pid],
                               "low_history_evidence":(ti.low_history_evidence or {}).get(pid),
                               "authorized_data_field_coverage": {
                                   schema:{"fields_present":len(values[(str(ti.team_id),str(pid))]["features"]),
                                           "sample_games":values[(str(ti.team_id),str(pid))]["sample_games"]}
                                   for schema,values in licensed_profiles
                                   if (str(ti.team_id),str(pid)) in values},
                               "external_tracking_model_effect":("RESEARCH_SWITCH_TRACKED_OPPORTUNITIES_NOT_FORWARD_VALIDATED"
                                                                 if switches.get("tracking_opportunity_role") else "SOURCE_QA_ONLY_NOT_PROMOTED"),
                               "role_change": {"status": role_audit[pid]["status"],
                                               "candidate_metrics": role_audit[pid].get("candidate_metrics", []),
                                               "shadow_only": True},
                               "participation_recency_trial": recency_play_trial.get(str(pid)),
                               "uncertainty_audit": forecast_uncertainty(samp, mins, float(pa.get(pid, 1.0))),
                               "calibration": calib.get(m)})
                    if m == "three_pointers_made":
                        nr["shot_volume_diagnostics"] = shot_diagnostics
                        if "three_attempts_mean" in shot_diagnostics:
                            nr["three_attempts_mean"] = shot_diagnostics["three_attempts_mean"]
                    new_rows.append(nr)
        name_of = {str(r["player_id"]): r["player"] for r in g3["rows"]}
        name_of.update({str(p["id"]):p["name"] for p in pg["players"]})
        for r in new_rows:
            for dep in r.get("depends_on", []):
                dep["if_out_name"] = name_of.get(dep["if_out"], dep["if_out"])
        # All markets now use V5's original simulated distribution. There is
        # no consultation of V4 statistical forecasts or ensemble averages.
        for row in new_rows:
            row.pop("blend", None)
            row.pop("research_fixed_event_component_probabilities", None)
        rank_for_screen(new_rows)
        for r in new_rows:
            # Preserve conditional chance, and separately report the chance
            # including DNP. Never substitute a lower threshold.
            if r.get("mean_basis") == "CONDITIONAL_ON_PLAYING":
                target = whole(float(r["mean"]))
                if target >= 1:
                    r["reach_probabilities"] = reach_with_dnp(
                        reach_prob(r["cdf_lattice"]["cdf"], target),
                        float(r["p_active"]), target)
            trim_lattice(r)
        for r in g3["rows"]:
            if ((r["reported_status"] == "OUT" and str(r["player_id"]) not in officially_available)
                    or str(r["player_id"]) in official_out or str(r["player_id"]) in certified_inactive):
                out_row=dict(r)
                if str(r["player_id"]) in certified_inactive:
                    out_row["reported_status"] = "OUT"
                    out_row["p_active"] = 0.0
                    out_row["mean_basis"] = "EXCLUDED_CONFIRMED_INACTIVE"
                    out_row["availability_source"] = "CERTIFIED_PREGAME_INACTIVE"
                if str(r["player_id"]) in official_out:
                    out_row["reported_status"]="OUT"
                    out_row["p_active"]=0.0
                    out_row["availability_source"]="OFFICIAL_NBA_PDF"
                    out_row["availability_published_at_utc"]=rep_by[str(r["player_id"])]["published_at"]
                new_rows.append(out_row)
        g5 = dict(g3)
        g5.update({"rows": new_rows, "rows_count": len(new_rows), "model_version": active_model_version, "forecast_kind": "V5_SHADOW",
                   "forecast_at_utc": now.isoformat(), "asof_utc": now.isoformat(), "model_simulations": a.sims,
                   "uses_v4_forecast_predictions": False,
                   "uses_v3_derived_roster_availability": True,
                   "projection_source": (
                       "V5_INDEPENDENT_EMPIRICAL_GAME_HISTORY_JOINT_WORLD"
                       if empirical_enabled else
                       "V5_LEARNED_NEXT_GAME_OPPORTUNITY_PLUS_CONNECTED_SIM"
                       if head_enabled else "V5_GAME_SIMULATION_ONLY"),
                   "empirical_game_projection_active": empirical_enabled,
                   "world_simulation_kind": (sim.get("world_kind") if empirical_enabled
                                             else "POSSESSION_BY_POSSESSION_COMPLETE_GAME"),
                   "native_possession_reference_simulations": a.sims,
                   "null_starter_closer_probabilities_explained": (
                       "Empirical game stat head cannot infer precise on-court possession sequence"
                       if empirical_enabled else None),
                   "learned_head_training_cutoff": str(head_train_before) if head_enabled else None,
                   "learned_head_historical_examples": head.training_examples if head is not None else None,
                   "learned_head_modified_profiles": {"home": head_home_audit, "away": head_away_audit},
                   "dependency_sensitivity_reruns": 6 if a.compute_sensitivity else 0,
                   "dependency_sensitivity_status": (
                       "NOT_APPLICABLE_TO_EMPIRICAL_NUMERICAL_HEAD"
                       if empirical_enabled else
                       "OPTIONAL_RESEARCH_RERUNS" if a.compute_sensitivity
                       else "SKIPPED_FOR_TIMELY_PREGAME_RELEASE"),
                   "pace_used": pace, "official_foul_multiplier": ctx["ft_mult"], "simulation_pieces_on": switches or "defaults",
                   "roster_integrity_audit": roster_integrity,
                   "source_roster_recovered_player_ids": sorted(
                       str(p["id"]) for p in pg["players"]
                       if p.get("source_roster_recovered") and
                          str(p["id"]) in {str(pid) for ti in (th, ta) for pid in ti.ids}),
                   "source_roster_zero_prior_boxes_not_projected": sum(
                       int(item.get("prior_box_games", 0)) == 0
                       for entries in (g3.get("source_roster") or {}).values()
                       for item in entries),
                   "roster_recovery_policy": "PRETIP_VERIFIED_MEMBERSHIP_AND_REAL_PRIOR_NBA_BOX_ONLY",
                   "role_change_audit": role_audit,
                   "archetype_role_audit": archetypes,
                    "tracking_role_audit": tracking_role_audit,
                   "archetype_model_effect": "DIAGNOSTIC_ONLY_NOT_PROMOTED",
                   "low_history_model_effect": "EXPERIMENTAL_UNPROMOTED" if try_cold else "OFF",
                   "players_with_cold_start_prior": sum(len(t.low_history_evidence or {}) for t in (th,ta)),
                   "official_injury_matches": sum(1 for v in rep_by.values() if v["fresh_official"]),
                   "official_report_out_count": len(official_out),
                   "official_report_available_count": len(officially_available),
                   "certified_pregame_team_effect": pregame_team_effect,
                   "certified_pregame_source_captured_at_utc": pregame_audit.get("captured_at_utc"),
                   "role_change_model_effect": "SHADOW_ONLY_NO_PROJECTION_ADJUSTMENT",
                   "participation_recency_trial_status": ("RESEARCH_SWITCH_ENABLED_UNPROVEN" if switches.get("recency_play_probability") else "PROSPECTIVE_PRETIP_SHADOW_SAVED_NO_NUMERICAL_EFFECT"),
                   "uncertainty_model_effect": "DIAGNOSTIC_ONLY; MINUTES_AND_DNP_VARIANCE_CONSERVED"})
        out_games.append(g5)
        print("simulated", g3["away"], "at", g3["home"], "rows", len(new_rows), flush=True)
    doc = {k: v for k, v in v3.items() if k not in ("games", "skipped")}
    doc.update({"games": out_games, "games_forecast": len(out_games), "skipped": skipped, "model_version": active_model_version,
                "generated_at_utc": now.isoformat(), "model_promoted": False, "v5_training_games": len(games),
                "v5_history_through": games[-1]["date"], "v3_source_sha256": sha(Path(a.v3)),
                "authorized_source_quality": source_audits,
                "certified_pregame_source_audit": pregame_audit,
                "authorized_source_model_effect":"DIAGNOSTIC_ONLY_NOT_PROMOTED",
                "uses_v4_forecast_predictions": False,
                "uses_v3_derived_roster_availability": True,
                "learned_opportunity_head_active": head_enabled,
                "empirical_game_projection_active": empirical_enabled,
                "empirical_game_worlds": a.sims if empirical_enabled else 0,
                "empirical_game_model_research_limit": (
                    "Historical paired tests used retrospectively known rosters; "
                    "live first-seen outcomes must be graded for genuine forward certification."
                    if empirical_enabled else None),
                "learned_opportunity_head_train_before": str(head_train_before) if head_enabled else None,
                "note": (
                    "NBA V5: independent empirical player-game joint worlds produce the final "
                    "statistical projection, with the original 10000-world possession reference "
                    "run separately, no averaging or V4/V3 forecast borrowing. "
                    if empirical_enabled else
                    "NBA V5: native full-game possession simulation is the final projection "
                    "for every market. No V4 mixture. "
                ) +
                "V3 supplies roster/participation inputs until source decoupling; "
                "official injury and lineup evidence can update availability. No sportsbook input."})
    Path(a.out).write_text(json.dumps(doc, separators=(",", ":")))
    if a.archive:
        for g5 in out_games:
            tip = dt.datetime.fromisoformat(g5["tipoff_utc"])
            if tip - now < dt.timedelta(minutes=15):
                continue                                           # never freeze or update inside the last 15 minutes
            one = {k: v for k, v in doc.items() if k not in ("games",)}
            one.update({"games": [g5], "games_forecast": 1})
            for kind in ("first", "last"):
                if kind == "last" and tip - now > dt.timedelta(hours=4):
                    continue                                       # the last pre-tip version only matters close to the game
                path = Path(a.archive) / kind / (g5["game_id"] + ".json.gz")
                if kind == "first" and path.exists():
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                with gzip.open(path, "wt", compresslevel=9) as fh:
                    fh.write(json.dumps(one, separators=(",", ":")))
    print("games", len(out_games), "skipped", skipped)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
