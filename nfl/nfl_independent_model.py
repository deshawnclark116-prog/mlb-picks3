"""Independent NFL no-hindsight direct pregame projection engine.

Trains 4 pure-Python histogram quantile (tau=0.5 / L1) GBDT models strictly on
completed prior games before kickoff, uses live ESPN schedule/odds + Sleeper
roster/injuries + nflverse injury reports to block Out/Doubtful/IR/Suspended
players, and emits pre-kickoff forecasts with 2025 out-of-sample closeness
confidence. Never uses V2/Phase1 predictions or fabricates sportsbook edges.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import hashlib
import json
import math
import urllib.request
from pathlib import Path
from typing import Any

from nfl.features import (
    BLOCKED_INJURY_STATUSES,
    MARKETS,
    MARKET_SPECS,
    build_historical_state_and_dataset,
    make_feature_vector,
    mean,
    norm_name,
    norm_team,
    parse_float,
    parse_inj_status,
)
from nfl.nfl_independent_confidence import (
    SCHEMA as CONFIDENCE_SCHEMA,
    WINDOWS,
    confidence_from_calibration,
    fit_gbdt_for_market,
    read_or_build_calibration,
)

SCHEMA = "NFL_INDEPENDENT_DIRECT_LIVE_PREGAME_V1"
VERSION = "nfl-independent-direct-l1-gbdt-v1"
ESPN_SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
SLEEPER_PLAYERS_URL = "https://api.sleeper.app/v1/players/nfl"
NFLVERSE_GAMES_URL = "https://github.com/nflverse/nfldata/raw/master/data/games.csv"
NFLVERSE_STATS_URL = "https://github.com/nflverse/nflverse-data/releases/download/stats_player/stats_player_week_{year}.csv"
NFLVERSE_SNAPS_URL = "https://github.com/nflverse/nflverse-data/releases/download/snap_counts/snap_counts_{year}.csv"
NFLVERSE_INJ_URL = "https://github.com/nflverse/nflverse-data/releases/download/injuries/injuries_{year}.csv"

MIN_PREGAME_BUFFER_SEC = 60
MAX_SCHEDULE_HOURS = 120
MIN_PRIOR_GAMES = 2
MIN_TRAIN_ROWS = {
    "rushing_yards": 150,
    "receiving_yards": 200,
    "receptions": 200,
    "passing_yards": 100,
}


def utc_parse(iso: str) -> dt.datetime:
    at = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    if at.tzinfo is None:
        raise ValueError("NFL_INDEPENDENT_UNTIMED_SOURCE")
    return at.astimezone(dt.timezone.utc)


def download_if_needed(url: str, dest: Path, *, max_age_sec: int = 3600) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 100:
        age = dt.datetime.now(dt.timezone.utc).timestamp() - dest.stat().st_mtime
        if age < max_age_sec:
            return dest
    req = urllib.request.Request(url, headers={"User-Agent": "PropEdgeNFL/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
    if not data:
        raise ValueError(f"NFL_INDEPENDENT_EMPTY_DOWNLOAD_{url}")
    dest.write_bytes(data)
    return dest


def fetch_json(url: str) -> tuple[Any, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "PropEdgeNFL/1.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw = resp.read()
    sha = hashlib.sha256(raw).hexdigest()
    return json.loads(raw.decode("utf-8")), sha


def sha256_files(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths, key=lambda x: x.name):
        h.update(p.read_bytes())
    return h.hexdigest()


def parse_espn_schedule(scoreboard: dict[str, Any], now: dt.datetime) -> tuple[int, int, list[dict[str, Any]]]:
    season = int(scoreboard.get("season", {}).get("year") or now.year)
    week = int(scoreboard.get("week", {}).get("number") or 1)
    upcoming: list[dict[str, Any]] = []
    for ev in scoreboard.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        ko = utc_parse(ev["date"])
        if ko <= now + dt.timedelta(seconds=MIN_PREGAME_BUFFER_SEC):
            continue
        if ko > now + dt.timedelta(hours=MAX_SCHEDULE_HOURS):
            continue
        competitors = comp.get("competitors") or []
        home_c = next((c for c in competitors if c.get("homeAway") == "home"), None)
        away_c = next((c for c in competitors if c.get("homeAway") == "away"), None)
        if not home_c or not away_c:
            continue
        home_abbr = norm_team(home_c["team"]["abbreviation"])
        away_abbr = norm_team(away_c["team"]["abbreviation"])
        if not home_abbr or not away_abbr or home_abbr == away_abbr:
            continue
        odds = (comp.get("odds") or [{}])[0]
        # ESPN odds.spread is from home team perspective (negative = home favored).
        # Convert to nflverse convention (positive = home favored).
        raw_spread = parse_float(odds.get("spread"))
        spread_line = -raw_spread if raw_spread is not None else 0.0
        total_line = parse_float(odds.get("overUnder")) or 44.0
        venue = comp.get("venue") or {}
        is_dome = 1 if venue.get("indoor") else 0
        upcoming.append({
            "game_id": str(ev["id"]),
            "espn_event_id": str(ev["id"]),
            "season": season,
            "week": week,
            "home": home_abbr,
            "away": away_abbr,
            "home_name": home_c["team"].get("displayName", home_abbr),
            "away_name": away_c["team"].get("displayName", away_abbr),
            "kickoff_utc": ko.isoformat(),
            "spread_line": spread_line,
            "total_line": total_line,
            "is_dome": is_dome,
        })
    upcoming.sort(key=lambda g: (g["kickoff_utc"], g["game_id"]))
    return season, week, upcoming


def enrich_games_from_nflverse(upcoming: list[dict[str, Any]], games_path: Path) -> None:
    by_match: dict[tuple[int, int, str, str], dict[str, str]] = {}
    with open(games_path, "r", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            yr = int(float(r.get("season") or 0))
            wk = int(float(r.get("week") or 0))
            ht = norm_team(r.get("home_team"))
            at = norm_team(r.get("away_team"))
            by_match[(yr, wk, ht, at)] = r
    for g in upcoming:
        ref = by_match.get((g["season"], g["week"], g["home"], g["away"]))
        if not ref:
            continue
        sp = parse_float(ref.get("spread_line"))
        tl = parse_float(ref.get("total_line"))
        if sp is not None and g["spread_line"] == 0.0:
            g["spread_line"] = sp
        if tl is not None and g["total_line"] == 44.0:
            g["total_line"] = tl
        roof = (ref.get("roof") or "").lower()
        is_dome = 1 if roof in ("dome", "closed") or g.get("is_dome") else 0
        g["is_dome"] = is_dome
        g["wind"] = 0.0 if is_dome else (parse_float(ref.get("wind")) or 7.0)
        g["temp"] = 70.0 if is_dome else (parse_float(ref.get("temp")) or 60.0)
        g["home_rest"] = parse_float(ref.get("home_rest")) or 7.0
        g["away_rest"] = parse_float(ref.get("away_rest")) or 7.0
        g["home_qb_id"] = ref.get("home_qb_id") or ""
        g["away_qb_id"] = ref.get("away_qb_id") or ""


def load_week_injuries(inj_paths: list[Path], season: int, week: int) -> dict[tuple[str, str], tuple[int, int, str]]:
    out: dict[tuple[str, str], tuple[int, int, str]] = {}
    for ip in inj_paths:
        if not ip.exists():
            continue
        with open(ip, "r", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if int(float(r.get("season") or 0)) != season or int(float(r.get("week") or 0)) != week:
                    continue
                tm = norm_team(r.get("team"))
                nm = norm_name(r.get("full_name"))
                rs = (r.get("report_status") or "").strip()
                st, pr = parse_inj_status(rs, r.get("practice_status"))
                out[(tm, nm)] = (st, pr, rs.upper() or "QUESTIONABLE" if st else "ACTIVE_UNVERIFIED")
    return out


def extract_live_roster_by_team(
    sleeper_players: dict[str, Any],
    teams_needed: set[str],
    state: dict[str, Any],
) -> tuple[dict[str, list[dict[str, Any]]], set[tuple[str, str]]]:
    """Build active roster candidates per team + explicitly blocked injured/inactive keys."""
    by_team: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    blocked_keys: set[tuple[str, str]] = set()
    name_to_pids = state["name_to_pids"]
    player_hist = state["player_hist"]
    seen_pids_per_team: dict[str, set[str]] = collections.defaultdict(set)

    for raw in sleeper_players.values():
        if not isinstance(raw, dict):
            continue
        pos = (raw.get("position") or "").strip().upper()
        if pos not in ("QB", "RB", "WR", "TE"):
            continue
        tm = norm_team(raw.get("team"))
        if not tm or tm not in teams_needed:
            continue
        full_name = (raw.get("full_name") or f"{raw.get('first_name', '')} {raw.get('last_name', '')}").strip()
        if not full_name:
            continue
        nm = norm_name(full_name)
        inj_raw = (raw.get("injury_status") or "").strip().upper()
        roster_status = (raw.get("status") or "").strip().upper()
        is_active_flag = raw.get("active") is not False

        if inj_raw in BLOCKED_INJURY_STATUSES or roster_status in BLOCKED_INJURY_STATUSES or not is_active_flag:
            blocked_keys.add((tm, nm))
            continue

        gsis = (raw.get("gsis_id") or "").strip()
        cand_pids = set()
        if gsis and gsis in player_hist:
            cand_pids.add(gsis)
        cand_pids.update(name_to_pids.get((tm, nm), set()))
        if not cand_pids:
            cand_pids.update(name_to_pids.get(("", nm), set()))
        # Filter candidate pids to those with actual prior history and whose last recorded team matches OR has prior history
        best_pid = None
        best_score = -1
        for pid in cand_pids:
            ph = player_hist.get(pid, [])
            if len(ph) < MIN_PRIOR_GAMES:
                continue
            same_team_recent = sum(1 for x in ph[-6:] if x["team"] == tm)
            score = same_team_recent * 100 + len(ph)
            if score > best_score:
                best_score = score
                best_pid = pid
        if not best_pid or best_pid in seen_pids_per_team[tm]:
            continue
        seen_pids_per_team[tm].add(best_pid)
        st, pr = parse_inj_status(inj_raw, "")
        by_team[tm].append({
            "player": full_name,
            "player_id": best_pid,
            "team": tm,
            "pos": pos,
            "inj_st": st,
            "inj_pr": pr,
            "reported_status": inj_raw if inj_raw else "ACTIVE_UNVERIFIED",
        })

    return by_team, blocked_keys


def generate_nfl_live_forecast(
    *,
    games_path: Path,
    stats_paths: list[Path],
    snap_paths: list[Path],
    inj_paths: list[Path],
    scoreboard: dict[str, Any],
    schedule_sha256: str,
    schedule_fetched_at: dt.datetime,
    sleeper_players: dict[str, Any],
    confidence_calibration: dict[str, Any] | None,
    now: dt.datetime,
) -> dict[str, Any]:
    season, week, upcoming = parse_espn_schedule(scoreboard, now)
    enrich_games_from_nflverse(upcoming, games_path)
    history_sha = sha256_files([games_path, *stats_paths])

    root: dict[str, Any] = {
        "schema": SCHEMA,
        "model_version": VERSION,
        "generated_at_utc": now.isoformat(),
        "source_schedule_fetched_at_utc": schedule_fetched_at.isoformat(),
        "source_schedule_sha256": schedule_sha256,
        "source_game_history_sha256": history_sha,
        "v2_stat_means_not_used_in_independent_model": True,
        "model_2025_validation_arm": "direct_l1_gbdt",
        "no_hindsight_kickoff_barrier": True,
        "season": season,
        "week": week,
        "trained_through_season_week": None,
        "historical_completed_games_used": 0,
        "training_rows_by_market": {},
        "games": [],
        "games_forecast": 0,
        "players_forecast": 0,
        "rows_forecast": 0,
        "research_only": True,
        "official_bets": 0,
        "no_sportsbook_probability": True,
        "prospective_calibration_verified": False,
        "projections_conditional_on_playing": True,
        "individual_starter_certified": False,
        "projection_accuracy_confidence_source": CONFIDENCE_SCHEMA if confidence_calibration else None,
        "projection_accuracy_calibration_sha256": hashlib.sha256(
            json.dumps(confidence_calibration, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest() if confidence_calibration else None,
        "projection_accuracy_definition": "PROB_ACTUAL_WITHIN_PLUS_MINUS_OF_OWN_MODEL_PREDICTION_IF_PLAYS",
        "projection_accuracy_windows": WINDOWS,
        "projection_accuracy_not_a_bookmaker_hit_probability": True,
        "projection_accuracy_forward_2026_calibrated": False,
    }

    if not upcoming:
        root["status"] = "NO_UPCOMING_PREGAME_GAMES"
        return root

    earliest_kickoff = min(utc_parse(g["kickoff_utc"]) for g in upcoming)
    cutoff_utc = min(earliest_kickoff, now)
    rows_by_market, state = build_historical_state_and_dataset(
        games_path,
        stats_paths,
        snap_paths,
        inj_paths,
        cutoff_utc=cutoff_utc,
    )
    root["trained_through_season_week"] = state["latest_completed_season_week"]
    root["historical_completed_games_used"] = state["completed_games_count"]

    models = {}
    train_counts = {}
    for mkt in MARKETS:
        sample = rows_by_market[mkt]
        if len(sample) < MIN_TRAIN_ROWS[mkt]:
            raise ValueError(f"NFL_INDEPENDENT_INSUFFICIENT_TRAINING_{mkt}")
        models[mkt] = fit_gbdt_for_market(mkt, sample)
        train_counts[mkt] = {"training_player_games": len(sample)}
    root["training_rows_by_market"] = train_counts

    player_hist = state["player_hist"]
    def_allowed = state["def_allowed"]
    qb_hist = state["qb_hist"]
    team_last_qb = state["team_last_qb"]

    teams_needed = {g["home"] for g in upcoming} | {g["away"] for g in upcoming}
    roster_by_team, blocked_keys = extract_live_roster_by_team(sleeper_players, teams_needed, state)
    nflverse_wk_inj = load_week_injuries(inj_paths, season, week)

    # Also add nflverse Out/Doubtful players into blocked_keys
    for (tm, nm), (st, _, _) in nflverse_wk_inj.items():
        if tm in teams_needed and st >= 2:
            blocked_keys.add((tm, nm))

    # Compute vacated teammate carries/targets from blocked players per team
    tm_vacated: dict[tuple[str, str], dict[str, float]] = collections.defaultdict(
        lambda: {"out_carries": 0.0, "q_carries": 0.0, "out_targets": 0.0, "q_targets": 0.0}
    )
    for (tm, nm) in blocked_keys:
        pids = state["name_to_pids"].get((tm, nm), set())
        for pid in pids:
            ph = player_hist.get(pid, [])
            if not ph:
                continue
            pos = ph[-1]["pos"]
            c3 = mean([x["carries"] for x in ph[-3:]])
            t3 = mean([x["targets"] for x in ph[-3:]])
            role = "RB" if pos == "RB" else ("PASS_CATCHER" if pos in ("WR", "TE", "RB") else None)
            if role:
                tm_vacated[(tm, role)]["out_carries"] += c3
                tm_vacated[(tm, role)]["out_targets"] += t3
            break

    for g in upcoming:
        skipped: collections.Counter[str] = collections.Counter()
        feature_rows: dict[str, list[tuple[str, str, list[float], float]]] = {m: [] for m in MARKETS}
        player_entries: dict[tuple[str, str], dict[str, Any]] = {}

        for side in ("away", "home"):
            team = g[side]
            opp = g["home" if side == "away" else "away"]
            is_home = 1 if side == "home" else 0
            spread_line = g.get("spread_line") or 0.0
            team_spread = spread_line if is_home else -spread_line
            total_line = g.get("total_line") or 44.0
            wind = g.get("wind", 7.0)
            temp = g.get("temp", 60.0)
            is_dome = g.get("is_dome", 0)
            rest = g.get("home_rest", 7.0) if is_home else g.get("away_rest", 7.0)
            qb_id = g.get("home_qb_id") if is_home else g.get("away_qb_id")
            prev_qb = team_last_qb.get(team)
            qb_changed = 1 if (prev_qb and qb_id and prev_qb != qb_id) else 0
            qh = qb_hist.get(qb_id or "", [])
            qb_avg_pass_yds = mean([x["pass_yds"] for x in qh[-5:]]) if qh else 220.0
            qb_avg_att = mean([x["att"] for x in qh[-5:]]) if qh else 32.0

            candidates = roster_by_team.get(team, [])
            for cand in candidates:
                pid = cand["player_id"]
                pos = cand["pos"]
                nm = norm_name(cand["player"])
                nv_inj = nflverse_wk_inj.get((team, nm))
                inj_st = max(cand["inj_st"], nv_inj[0] if nv_inj else 0)
                inj_pr = max(cand["inj_pr"], nv_inj[1] if nv_inj else 0)
                rep_status = cand["reported_status"]
                if nv_inj and nv_inj[0] >= 2:
                    rep_status = nv_inj[2]
                if inj_st >= 2 or (team, nm) in blocked_keys or rep_status.upper() in BLOCKED_INJURY_STATUSES:
                    skipped["INJURY_OR_INACTIVE_BLOCKED"] += 1
                    continue

                ph = player_hist.get(pid, [])
                if len(ph) < MIN_PRIOR_GAMES:
                    skipped["INSUFFICIENT_HISTORY"] += 1
                    continue
                if ph[-1]["team"] != team and not any(x["team"] == team for x in ph[-4:]):
                    skipped["NO_RECENT_TEAM_ROLE_PROOF"] += 1
                    continue

                has_any = False
                recent_opps_3g = 0.0
                for mkt in MARKETS:
                    spec = MARKET_SPECS[mkt]
                    if pos not in spec["positions"]:
                        continue
                    vol_key = spec["vol_key"]
                    l3_vol = mean([x[vol_key] for x in ph[-3:]])
                    if l3_vol < spec["min_last3_vol"]:
                        continue
                    recent_opps_3g = max(recent_opps_3g, l3_vol)
                    def_sub = ("RB" if pos == "RB" else ("TE" if pos == "TE" else "WR")) if mkt in ("receiving_yards", "receptions") else "ALL"
                    def_fallback = 115.0 if mkt == "rushing_yards" else (225.0 if mkt == "passing_yards" else (11.0 if mkt == "receptions" else 130.0))
                    def_h = def_allowed.get((opp, mkt, def_sub), [])
                    opp_allowed_pos = mean(def_h[-6:]) if len(def_h) >= 3 else def_fallback
                    vac = tm_vacated[(team, "RB" if mkt == "rushing_yards" else "PASS_CATCHER")]
                    tm_out_vol = vac["out_carries"] if mkt == "rushing_yards" else vac["out_targets"]
                    tm_quest_vol = vac["q_carries"] if mkt == "rushing_yards" else vac["q_targets"]

                    feats, baseline = make_feature_vector(
                        market=mkt,
                        season=season,
                        pos=pos,
                        ph=ph,
                        team_spread=team_spread,
                        total_line=total_line,
                        is_home=is_home,
                        wind=wind,
                        temp=temp,
                        is_dome=is_dome,
                        rest=rest,
                        opp_allowed_pos=opp_allowed_pos,
                        inj_st=inj_st,
                        inj_pr=inj_pr,
                        tm_out_vol=tm_out_vol,
                        tm_quest_vol=tm_quest_vol,
                        qb_changed=qb_changed,
                        qb_avg_pass_yds=qb_avg_pass_yds,
                        qb_avg_att=qb_avg_att,
                    )
                    feature_rows[mkt].append((team, pid, feats, baseline))
                    has_any = True

                if has_any:
                    player_entries[(team, pid)] = {
                        "player": cand["player"],
                        "player_id": pid,
                        "team": team,
                        "position": pos,
                        "reported_status": rep_status,
                        "active_or_starter_certified": False,
                        "recent_opportunities_3g": round(recent_opps_3g, 2),
                        "history_games": len(ph),
                        "predictions": {},
                        "prior_recent3": {},
                        "projection_accuracy_confidence": {},
                    }
                else:
                    skipped["BELOW_OPPORTUNITY_THRESHOLD"] += 1

        for mkt, items in feature_rows.items():
            if not items:
                continue
            preds = models[mkt].predict([x[2] for x in items])
            for (team, pid, _, baseline), raw in zip(items, preds):
                if not math.isfinite(raw) or raw < 0:
                    raise ValueError("NFL_INDEPENDENT_NONFINITE_PREDICTION")
                entry = player_entries[(team, pid)]
                val = round(float(raw), 1)
                entry["predictions"][mkt] = val
                entry["prior_recent3"][mkt] = round(float(baseline), 1)
                if confidence_calibration is not None:
                    entry["projection_accuracy_confidence"][mkt] = confidence_from_calibration(
                        confidence_calibration, mkt, float(raw)
                    )

        players_list = sorted(
            player_entries.values(),
            key=lambda p: (
                -max(
                    p["predictions"].get("receiving_yards", 0.0),
                    p["predictions"].get("rushing_yards", 0.0),
                    p["predictions"].get("passing_yards", 0.0) * 0.35,
                ),
                p["player"],
            ),
        )
        root["games"].append({
            "game_id": g["game_id"],
            "espn_event_id": g["espn_event_id"],
            "season": g["season"],
            "week": g["week"],
            "home": g["home"],
            "away": g["away"],
            "home_name": g["home_name"],
            "away_name": g["away_name"],
            "kickoff_utc": g["kickoff_utc"],
            "forecast_at_utc": now.isoformat(),
            "spread_line": g["spread_line"],
            "total_line": g["total_line"],
            "players_forecast": len(players_list),
            "rows_count": sum(len(p["predictions"]) for p in players_list),
            "players": players_list,
            "skipped_player_reasons": dict(skipped),
        })

    root["games_forecast"] = len(root["games"])
    root["players_forecast"] = sum(g["players_forecast"] for g in root["games"])
    root["rows_forecast"] = sum(g["rows_count"] for g in root["games"])
    root["status"] = "LIVE_PREGAME_RESEARCH_AVAILABLE" if root["rows_forecast"] > 0 else "NO_ELIGIBLE_PLAYER_HISTORY"
    return root


def write_and_freeze(doc: dict[str, Any], out_path: str | Path, archive_dir: str | Path = "") -> int:
    output = Path(out_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(doc, separators=(",", ":"), sort_keys=True) + "\n", encoding="utf-8")
    frozen = 0
    if archive_dir:
        first_dir = Path(archive_dir) / "first"
        first_dir.mkdir(parents=True, exist_ok=True)
        for g in doc.get("games", []):
            file = first_dir / f"{g['game_id']}.json"
            if file.exists():
                continue
            snap = {k: v for k, v in doc.items() if k != "games"}
            snap["games"] = [g]
            snap["games_forecast"] = 1
            snap["players_forecast"] = g["players_forecast"]
            snap["rows_forecast"] = g["rows_count"]
            snap["first_pre_kickoff_numerical_forecast"] = True
            try:
                with file.open("x", encoding="utf-8") as fp:
                    json.dump(snap, fp, separators=(",", ":"), sort_keys=True)
                frozen += 1
            except FileExistsError:
                pass
    return frozen


def sync_nflverse_data(data_dir: Path, start_year: int, end_year: int) -> tuple[Path, list[Path], list[Path], list[Path]]:
    games_path = download_if_needed(NFLVERSE_GAMES_URL, data_dir / "games.csv", max_age_sec=1800)
    stats_paths: list[Path] = []
    snap_paths: list[Path] = []
    inj_paths: list[Path] = []
    for yr in range(start_year, end_year + 1):
        age = 1800 if yr >= end_year - 1 else 7 * 86400
        stats_paths.append(download_if_needed(NFLVERSE_STATS_URL.format(year=yr), data_dir / f"stats_{yr}.csv", max_age_sec=age))
        snap_paths.append(download_if_needed(NFLVERSE_SNAPS_URL.format(year=yr), data_dir / f"snaps_{yr}.csv", max_age_sec=age))
        inj_paths.append(download_if_needed(NFLVERSE_INJ_URL.format(year=yr), data_dir / f"inj_{yr}.csv", max_age_sec=age))
    return games_path, stats_paths, snap_paths, inj_paths


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="/tmp/nfl_research")
    ap.add_argument("--start-year", type=int, default=2019)
    ap.add_argument("--end-year", type=int, default=2026)
    ap.add_argument("--confidence-file", default="docs/nfl_independent_live/calibration.json")
    ap.add_argument("--out", default="docs/nfl_independent_live/latest.json")
    ap.add_argument("--archive", default="docs/nfl_independent_live")
    ap.add_argument("--schedule-file", default="")
    ap.add_argument("--sleeper-file", default="")
    ap.add_argument("--now", default="")
    args = ap.parse_args()

    fixed_now = utc_parse(args.now) if args.now else None
    now = fixed_now or dt.datetime.now(dt.timezone.utc)
    data_dir = Path(args.data_dir)
    games_path, stats_paths, snap_paths, inj_paths = sync_nflverse_data(data_dir, args.start_year, args.end_year)

    confidence = None
    if args.confidence_file:
        confidence = read_or_build_calibration(
            args.confidence_file, games_path, stats_paths, snap_paths, inj_paths, save=True
        )

    if args.schedule_file:
        raw_sb = Path(args.schedule_file).read_bytes()
        sb = json.loads(raw_sb.decode("utf-8"))
        sb_sha = hashlib.sha256(raw_sb).hexdigest()
        sb_at = now
    else:
        sb, sb_sha = fetch_json(ESPN_SCOREBOARD_URL)
        sb_at = dt.datetime.now(dt.timezone.utc)

    if args.sleeper_file:
        sleeper = json.loads(Path(args.sleeper_file).read_text(encoding="utf-8"))
    else:
        sleeper, _ = fetch_json(SLEEPER_PLAYERS_URL)

    if fixed_now is None:
        now = dt.datetime.now(dt.timezone.utc)

    doc = generate_nfl_live_forecast(
        games_path=games_path,
        stats_paths=stats_paths,
        snap_paths=snap_paths,
        inj_paths=inj_paths,
        scoreboard=sb,
        schedule_sha256=sb_sha,
        schedule_fetched_at=sb_at,
        sleeper_players=sleeper,
        confidence_calibration=confidence,
        now=now,
    )
    frozen = write_and_freeze(doc, args.out, args.archive)
    print(
        "NFL_INDEPENDENT_LIVE_PREGAME",
        json.dumps({
            "generated_at_utc": doc["generated_at_utc"],
            "season": doc["season"],
            "week": doc["week"],
            "status": doc["status"],
            "games": doc["games_forecast"],
            "players": doc["players_forecast"],
            "market_projections": doc["rows_forecast"],
            "originals_frozen": frozen,
            "training_rows": doc["training_rows_by_market"],
            "official_bets": 0,
        }),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
