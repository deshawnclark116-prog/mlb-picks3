"""No-hindsight NFL feature builder for both historical training and live pregame scoring."""
from __future__ import annotations

import collections
import csv
import datetime as dt
import math
import re
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")

MARKETS = ("rushing_yards", "receiving_yards", "receptions", "passing_yards")
MARKET_SPECS = {
    "rushing_yards": {"vol_key": "carries", "min_last3_vol": 1.5, "prior_rate": 4.2, "positions": {"RB", "QB"}},
    "receiving_yards": {"vol_key": "targets", "min_last3_vol": 1.0, "prior_rate": 7.8, "positions": {"WR", "TE", "RB"}},
    "receptions": {"vol_key": "targets", "min_last3_vol": 1.0, "prior_rate": 0.65, "positions": {"WR", "TE", "RB"}},
    "passing_yards": {"vol_key": "attempts", "min_last3_vol": 8.0, "prior_rate": 6.8, "positions": {"QB"}},
}

TEAM_ALIASES = {
    "WSH": "WAS",
    "LAR": "LA",
    "JAC": "JAX",
    "OAK": "LV",
    "SD": "LAC",
    "STL": "LA",
}

BLOCKED_INJURY_STATUSES = {
    "OUT",
    "DOUBTFUL",
    "INACTIVE",
    "IR",
    "PUP",
    "SUSPENDED",
    "SUS",
    "NFI",
    "INJURED RESERVE",
    "PHYSICALLY UNABLE TO PERFORM",
    "NON FOOTBALL INJURY",
}


def norm_team(abbr: str | None) -> str:
    t = (abbr or "").strip().upper()
    return TEAM_ALIASES.get(t, t)


def norm_name(name: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def parse_float(v: Any) -> float | None:
    if v is None or v == "" or v == "NA":
        return None
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def mean(vals: list[float]) -> float:
    return sum(vals) / len(vals) if vals else 0.0


def median(vals: list[float]) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    m = len(s) >> 1
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) * 0.5


def ewma(vals: list[float], alpha: float) -> float:
    if not vals:
        return 0.0
    e = vals[0]
    for v in vals[1:]:
        e = alpha * v + (1.0 - alpha) * e
    return e


def parse_game_kickoff_utc(g: dict[str, str]) -> dt.datetime | None:
    gd = (g.get("gameday") or "").strip()
    if not gd:
        return None
    gt = (g.get("gametime") or "13:00").strip() or "13:00"
    try:
        date_part = dt.date.fromisoformat(gd[:10])
        hh_str, mm_str = (gt.split(":") + ["0"])[:2]
        local = dt.datetime(
            date_part.year, date_part.month, date_part.day,
            int(hh_str), int(mm_str), tzinfo=EASTERN,
        )
        return local.astimezone(dt.timezone.utc)
    except Exception:
        return None


def is_completed_game(g: dict[str, str], cutoff_utc: dt.datetime | None = None) -> bool:
    if (g.get("home_score") or "").strip() == "" or (g.get("away_score") or "").strip() == "":
        return False
    hs = parse_float(g.get("home_score"))
    aws = parse_float(g.get("away_score"))
    if hs is None or aws is None or hs < 0 or aws < 0:
        return False
    if cutoff_utc is not None:
        ko = parse_game_kickoff_utc(g)
        if ko is None or ko >= cutoff_utc:
            return False
    return True


def parse_inj_status(report_status: str | None, practice_status: str | None = "") -> tuple[int, int]:
    rs = (report_status or "").strip().upper()
    ps = (practice_status or "").strip().upper()
    if rs in {"OUT", "IR", "PUP", "SUSPENDED", "SUS", "INACTIVE", "NFI"}:
        st = 3
    elif rs == "DOUBTFUL":
        st = 2
    elif rs == "QUESTIONABLE":
        st = 1
    else:
        st = 0
    if "DID NOT" in ps or ps == "DNP":
        pr = 2
    elif "LIMITED" in ps or ps == "LP":
        pr = 1
    else:
        pr = 0
    return st, pr


def make_feature_vector(
    *,
    market: str,
    season: int,
    pos: str,
    ph: list[dict[str, Any]],
    team_spread: float,
    total_line: float,
    is_home: int,
    wind: float,
    temp: float,
    is_dome: int,
    rest: float,
    opp_allowed_pos: float,
    inj_st: int,
    inj_pr: int,
    tm_out_vol: float,
    tm_quest_vol: float,
    qb_changed: int,
    qb_avg_pass_yds: float,
    qb_avg_att: float,
) -> tuple[list[float], float]:
    """Compute the 40-element no-lookahead feature vector and baseline recent average."""
    spec = MARKET_SPECS[market]
    vol_key = spec["vol_key"]
    prior_rate = spec["prior_rate"]

    cur = [x for x in ph if x["season"] == season]
    prior = [x for x in ph if x["season"] == season - 1]
    cur_avg = mean([x[market] for x in cur]) if cur else None
    prior_avg = mean([x[market] for x in prior]) if prior else None

    s_last3 = [x[market] for x in ph[-3:]]
    s_last5 = [x[market] for x in ph[-5:]]
    s_last8 = [x[market] for x in ph[-8:]]
    last3_stat = mean(s_last3)
    last5_stat = mean(s_last5)
    last5_med = median(s_last5)
    ewma8_stat = ewma(s_last8, 0.35)
    sd5_stat = math.sqrt(mean([(v - last5_stat) ** 2 for v in s_last5]))

    v_last3 = [x[vol_key] for x in ph[-3:]]
    v_last8 = [x[vol_key] for x in ph[-8:]]
    last1_vol = ph[-1][vol_key]
    last3_vol = mean(v_last3)
    ewma8_vol = ewma(v_last8, 0.40)
    prev_slice = [x[vol_key] for x in ph[-5:-2]]
    vol_trend = mean([x[vol_key] for x in ph[-2:]]) - (mean(prev_slice) if prev_slice else last3_vol)

    snaps = [x["snap_pct"] for x in ph if x["snap_pct"] is not None]
    snap1 = snaps[-1] if snaps else 0.5
    snap3 = mean(snaps[-3:]) if snaps else 0.5
    snap_trend = snap1 - snap3

    l16 = ph[-16:]
    tot_vol16 = sum(x[vol_key] for x in l16)
    tot_stat16 = sum(x[market] for x in l16)
    eff_prior_w = 120.0 if market == "passing_yards" else 25.0
    eff16 = (tot_stat16 + eff_prior_w * prior_rate) / (tot_vol16 + eff_prior_w)

    share_key = "rushing_yards" if market == "rushing_yards" else ("passing_yards" if market == "passing_yards" else "receiving_yards")
    shares3 = [x[vol_key] / x["team_vol"][share_key] if x["team_vol"][share_key] > 0 else 0.0 for x in ph[-3:]]
    share3 = mean(shares3)
    last_tv = ph[-1]["team_vol"][share_key]
    share1 = (last1_vol / last_tv) if last_tv > 0 else share3

    air3 = mean([x["air_yds"] for x in ph[-3:]]) if market in ("receiving_yards", "receptions") else (
        mean([x["pass_air"] for x in ph[-3:]]) if market == "passing_yards" else 0.0
    )
    wopr3 = mean([x["wopr"] for x in ph[-3:]]) if market in ("receiving_yards", "receptions") else 0.0
    implied_team_total = total_line / 2.0 + team_spread / 2.0

    feats = [
        float(len(cur)),
        float(cur_avg if cur_avg is not None else last3_stat),
        float(prior_avg if prior_avg is not None else last3_stat),
        float(last3_stat),
        float(last5_stat),
        float(last5_med),
        float(ewma8_stat),
        float(sd5_stat),
        float(last1_vol),
        float(last3_vol),
        float(ewma8_vol),
        float(vol_trend),
        float(share1),
        float(share3),
        float(snap1),
        float(snap3),
        float(snap_trend),
        float(eff16),
        float(ewma8_vol * eff16),
        float(team_spread),
        float(implied_team_total),
        float(total_line),
        float(is_home),
        float(wind),
        float(temp),
        float(is_dome),
        float(rest),
        float(opp_allowed_pos),
        float(inj_st),
        float(inj_pr),
        float(tm_out_vol),
        float(tm_quest_vol),
        float(qb_changed),
        float(qb_avg_pass_yds),
        float(qb_avg_att),
        float(air3),
        float(wopr3),
        1.0 if pos == "WR" else 0.0,
        1.0 if pos == "TE" else 0.0,
        1.0 if pos == "RB" else 0.0,
    ]
    return feats, float(last3_stat)


def _read_csv_rows(path: str | Path) -> list[dict[str, str]]:
    with open(path, "r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def build_historical_state_and_dataset(
    games_path: str | Path,
    stats_paths: list[str | Path],
    snap_paths: list[str | Path],
    inj_paths: list[str | Path],
    *,
    cutoff_utc: dt.datetime | None = None,
    max_season: int | None = None,
    min_season: int | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Build strictly chronological training rows and completed-only player/team state.

    Any game with empty scores or kickoff_utc >= cutoff_utc never enters
    either training targets or player/defense/QB rolling histories.
    """
    raw_games = _read_csv_rows(games_path)
    game_by_id: dict[str, dict[str, str]] = {}
    for g in raw_games:
        gid = g.get("game_id", "")
        if not gid:
            continue
        g_norm = dict(g)
        g_norm["home_team"] = norm_team(g.get("home_team"))
        g_norm["away_team"] = norm_team(g.get("away_team"))
        game_by_id[gid] = g_norm

    snap_by_year: dict[int, dict[tuple[str, str, str], float]] = collections.defaultdict(dict)
    for sp in snap_paths:
        for s in _read_csv_rows(sp):
            yr = int(float(s.get("season") or 0))
            if (max_season is not None and yr > max_season) or (min_season is not None and yr < min_season):
                continue
            pct = parse_float(s.get("offense_pct"))
            if pct is not None:
                key = (s.get("game_id", ""), norm_team(s.get("team")), norm_name(s.get("player")))
                snap_by_year[yr][key] = pct

    inj_by_year: dict[int, dict[tuple[int, str, str], tuple[int, int]]] = collections.defaultdict(dict)
    for ip in inj_paths:
        for r in _read_csv_rows(ip):
            yr = int(float(r.get("season") or 0))
            if (max_season is not None and yr > max_season) or (min_season is not None and yr < min_season):
                continue
            wk = int(float(r.get("week") or 0))
            st, pr = parse_inj_status(r.get("report_status"), r.get("practice_status"))
            key = (wk, norm_team(r.get("team")), norm_name(r.get("full_name")))
            inj_by_year[yr][key] = (st, pr)

    weekly_stats: dict[tuple[int, int], list[dict[str, str]]] = collections.defaultdict(list)
    for stp in stats_paths:
        for r in _read_csv_rows(stp):
            if r.get("season_type") != "REG":
                continue
            yr = int(float(r.get("season") or 0))
            if (max_season is not None and yr > max_season) or (min_season is not None and yr < min_season):
                continue
            wk = int(float(r.get("week") or 0))
            rn = dict(r)
            rn["team"] = norm_team(r.get("team"))
            rn["opponent_team"] = norm_team(r.get("opponent_team"))
            weekly_stats[(yr, wk)].append(rn)

    player_hist: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    name_to_pids: dict[tuple[str, str], set[str]] = collections.defaultdict(set)
    def_allowed: dict[tuple[str, str, str], list[float]] = collections.defaultdict(list)
    qb_hist: dict[str, list[dict[str, float]]] = collections.defaultdict(list)
    team_last_qb: dict[str, str] = {}
    rows_by_market: dict[str, list[dict[str, Any]]] = {m: [] for m in MARKETS}
    completed_games_count = 0
    latest_completed_season_week = ""

    for (yr, wk) in sorted(weekly_stats.keys()):
        wk_rows = weekly_stats[(yr, wk)]
        inj_idx = inj_by_year[yr]
        snap_idx = snap_by_year[yr]

        # Precompute strictly prior teammate vacated volume for this week
        tm_vacated: dict[tuple[str, str], dict[str, float]] = collections.defaultdict(
            lambda: {"out_carries": 0.0, "q_carries": 0.0, "out_targets": 0.0, "q_targets": 0.0}
        )
        for r in wk_rows:
            ph = player_hist.get(r.get("player_id", ""))
            if not ph:
                continue
            nm = norm_name(r.get("player_display_name") or r.get("player_name"))
            st, _ = inj_idx.get((wk, r["team"], nm), (0, 0))
            if st == 0:
                continue
            c3 = mean([x["carries"] for x in ph[-3:]])
            t3 = mean([x["targets"] for x in ph[-3:]])
            pos = r.get("position", "")
            role = "RB" if pos == "RB" else ("PASS_CATCHER" if pos in ("WR", "TE", "RB") else None)
            if not role:
                continue
            vac = tm_vacated[(r["team"], role)]
            if st >= 2:
                vac["out_carries"] += c3
                vac["out_targets"] += t3
            elif st == 1:
                vac["q_carries"] += c3
                vac["q_targets"] += t3

        wk_has_completed = False
        wk_game_ids = set()

        for r in wk_rows:
            g = game_by_id.get(r.get("game_id", ""))
            if not g or not is_completed_game(g, cutoff_utc=cutoff_utc):
                continue
            wk_has_completed = True
            wk_game_ids.add(g["game_id"])
            pid = r.get("player_id", "")
            pos = r.get("position", "")
            if pos not in ("QB", "RB", "WR", "TE") or not pid:
                continue
            ph = player_hist.get(pid)
            if not ph or len(ph) < 2:
                continue

            team = r["team"]
            opp = r["opponent_team"]
            is_home = 1 if g["home_team"] == team else 0
            total_line = parse_float(g.get("total_line")) or 45.0
            spread_line = parse_float(g.get("spread_line")) or 0.0
            team_spread = spread_line if is_home else -spread_line
            roof = (g.get("roof") or "").lower()
            is_dome = 1 if roof in ("dome", "closed") else 0
            wind = 0.0 if is_dome else (parse_float(g.get("wind")) or 7.0)
            temp = 70.0 if is_dome else (parse_float(g.get("temp")) or 60.0)
            rest = (parse_float(g.get("home_rest")) if is_home else parse_float(g.get("away_rest"))) or 7.0
            nm = norm_name(r.get("player_display_name") or r.get("player_name"))
            inj_st, inj_pr = inj_idx.get((wk, team, nm), (0, 0))
            qb_id = g.get("home_qb_id") if is_home else g.get("away_qb_id")
            prev_qb = team_last_qb.get(team)
            qb_changed = 1 if (prev_qb and qb_id and prev_qb != qb_id) else 0
            qh = qb_hist.get(qb_id or "", [])
            qb_avg_pass_yds = mean([x["pass_yds"] for x in qh[-5:]]) if qh else 220.0
            qb_avg_att = mean([x["att"] for x in qh[-5:]]) if qh else 32.0

            for mkt in MARKETS:
                spec = MARKET_SPECS[mkt]
                if pos not in spec["positions"]:
                    continue
                vol_key = spec["vol_key"]
                last3_vol = mean([x[vol_key] for x in ph[-3:]])
                if last3_vol < spec["min_last3_vol"]:
                    continue
                actual_val = max(0.0, parse_float(r.get(mkt)) or 0.0)
                def_sub = ("RB" if pos == "RB" else ("TE" if pos == "TE" else "WR")) if mkt in ("receiving_yards", "receptions") else "ALL"
                def_fallback = 115.0 if mkt == "rushing_yards" else (225.0 if mkt == "passing_yards" else (11.0 if mkt == "receptions" else 130.0))
                def_h = def_allowed.get((opp, mkt, def_sub), [])
                opp_allowed_pos = mean(def_h[-6:]) if len(def_h) >= 3 else def_fallback
                vac = tm_vacated[(team, "RB" if mkt == "rushing_yards" else "PASS_CATCHER")]
                tm_out_vol = vac["out_carries"] if mkt == "rushing_yards" else vac["out_targets"]
                tm_quest_vol = vac["q_carries"] if mkt == "rushing_yards" else vac["q_targets"]

                feats, baseline = make_feature_vector(
                    market=mkt,
                    season=yr,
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
                rows_by_market[mkt].append({
                    "season": yr,
                    "week": wk,
                    "game_id": g["game_id"],
                    "player_id": pid,
                    "team": team,
                    "opponent": opp,
                    "pos": pos,
                    "actual": actual_val,
                    "baseline": baseline,
                    "features": feats,
                })

        if not wk_has_completed:
            continue
        completed_games_count += len(wk_game_ids)
        latest_completed_season_week = f"{yr}-W{wk:02d}"

        # Advance completed histories strictly AFTER feature generation for this week
        team_totals: dict[tuple[str, str], dict[str, float]] = collections.defaultdict(
            lambda: {"rushing_yards": 0.0, "receiving_yards": 0.0, "passing_yards": 0.0}
        )
        game_def: dict[tuple[str, str, str, str], float] = collections.defaultdict(float)
        for r in wk_rows:
            g = game_by_id.get(r.get("game_id", ""))
            if not g or not is_completed_game(g, cutoff_utc=cutoff_utc):
                continue
            tk = (r["game_id"], r["team"])
            team_totals[tk]["rushing_yards"] += parse_float(r.get("carries")) or 0.0
            team_totals[tk]["receiving_yards"] += parse_float(r.get("targets")) or 0.0
            team_totals[tk]["passing_yards"] += parse_float(r.get("attempts")) or 0.0
            pos_g = "RB" if r.get("position") == "RB" else ("TE" if r.get("position") == "TE" else "WR")
            opp_tm = r["opponent_team"]
            game_def[(r["game_id"], opp_tm, "rushing_yards", "ALL")] += parse_float(r.get("rushing_yards")) or 0.0
            game_def[(r["game_id"], opp_tm, "passing_yards", "ALL")] += parse_float(r.get("passing_yards")) or 0.0
            game_def[(r["game_id"], opp_tm, "receiving_yards", pos_g)] += parse_float(r.get("receiving_yards")) or 0.0
            game_def[(r["game_id"], opp_tm, "receptions", pos_g)] += parse_float(r.get("receptions")) or 0.0

        for (_, opp_tm, mkt, pos_g), val in game_def.items():
            def_allowed[(opp_tm, mkt, pos_g)].append(val)

        for r in wk_rows:
            g = game_by_id.get(r.get("game_id", ""))
            if not g or not is_completed_game(g, cutoff_utc=cutoff_utc):
                continue
            pid = r.get("player_id", "")
            if not pid:
                continue
            disp_norm = norm_name(r.get("player_display_name"))
            short_norm = norm_name(r.get("player_name"))
            if disp_norm:
                name_to_pids[(r["team"], disp_norm)].add(pid)
                name_to_pids[("", disp_norm)].add(pid)
            if short_norm:
                name_to_pids[(r["team"], short_norm)].add(pid)
                name_to_pids[("", short_norm)].add(pid)
            sp = snap_idx.get((r["game_id"], r["team"], disp_norm))
            if sp is None:
                sp = snap_idx.get((r["game_id"], r["team"], short_norm))
            player_hist[pid].append({
                "season": yr,
                "week": wk,
                "team": r["team"],
                "pos": r.get("position", ""),
                "name": r.get("player_display_name") or r.get("player_name") or pid,
                "carries": parse_float(r.get("carries")) or 0.0,
                "targets": parse_float(r.get("targets")) or 0.0,
                "attempts": parse_float(r.get("attempts")) or 0.0,
                "rushing_yards": parse_float(r.get("rushing_yards")) or 0.0,
                "receiving_yards": parse_float(r.get("receiving_yards")) or 0.0,
                "receptions": parse_float(r.get("receptions")) or 0.0,
                "passing_yards": parse_float(r.get("passing_yards")) or 0.0,
                "air_yds": parse_float(r.get("receiving_air_yards")) or 0.0,
                "pass_air": parse_float(r.get("passing_air_yards")) or 0.0,
                "wopr": parse_float(r.get("wopr")) or 0.0,
                "snap_pct": sp,
                "team_vol": team_totals[(r["game_id"], r["team"])],
            })
            if r.get("position") == "QB" and (parse_float(r.get("attempts")) or 0.0) >= 10:
                qb_hist[pid].append({
                    "pass_yds": parse_float(r.get("passing_yards")) or 0.0,
                    "att": parse_float(r.get("attempts")) or 0.0,
                })
            is_home = g["home_team"] == r["team"]
            qb = g.get("home_qb_id") if is_home else g.get("away_qb_id")
            if qb:
                team_last_qb[r["team"]] = qb

    state = {
        "player_hist": player_hist,
        "name_to_pids": name_to_pids,
        "def_allowed": def_allowed,
        "qb_hist": qb_hist,
        "team_last_qb": team_last_qb,
        "completed_games_count": completed_games_count,
        "latest_completed_season_week": latest_completed_season_week,
    }
    return rows_by_market, state
