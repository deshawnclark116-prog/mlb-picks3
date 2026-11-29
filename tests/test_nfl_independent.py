"""Anti-leakage, Out/Doubtful exclusion, immutable archive, and calibration bounds tests."""
import csv
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nfl.features import build_historical_state_and_dataset
from nfl.nfl_independent_confidence import (
    PREDICTED_MEDIAN_BINS,
    SCHEMA as CONF_SCHEMA,
    WINDOWS,
    confidence_from_calibration,
    median_bin,
)
from nfl.nfl_independent_model import (
    SCHEMA,
    VERSION,
    generate_nfl_live_forecast,
    parse_espn_schedule,
    write_and_freeze,
)


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


def _build_synthetic_data(root: Path, future_corrupt_yds: int = 25):
    games_rows = []
    stats_rows = []
    snaps_rows = []
    inj_rows = []

    # Create 10 completed prior weeks in 2026 so training rows > MIN_TRAIN_ROWS
    for wk in range(1, 12):
        for g_idx in range(4):
            gid = f"2026_{wk:02d}_A{g_idx}_H{g_idx}"
            home = f"H{g_idx}"
            away = f"A{g_idx}"
            gameday = (dt.date(2026, 9, 6) + dt.timedelta(days=7 * (wk - 1))).isoformat()
            completed = wk <= 10
            games_rows.append({
                "game_id": gid,
                "season": 2026,
                "week": wk,
                "gameday": gameday,
                "gametime": "13:00",
                "home_team": home,
                "away_team": away,
                "home_score": 24 if completed else "",
                "away_score": 20 if completed else "",
                "spread_line": 3.5,
                "total_line": 46.5,
                "roof": "outdoors",
                "wind": 6,
                "temp": 65,
                "home_rest": 7,
                "away_rest": 7,
                "home_qb_id": f"QB_{home}",
                "away_qb_id": f"QB_{away}",
            })
            # If wk == 11 and future_corrupt_yds injected, mark as completed later or same-slot
            for tm, opp in ((home, away), (away, home)):
                # 1 QB, 3 RBs, 4 WRs, 2 TEs -> enough rows for passing/rushing/receiving/receptions
                players = [
                    (f"QB_{tm}", f"Quarterback {tm}", "QB", 34, 4, 245, 22, 0, 0, 0),
                    (f"RB1_{tm}", f"Runner One {tm}", "RB", 0, 16, 0, 72, 3, 2, 18),
                    (f"RB2_{tm}", f"Runner Two {tm}", "RB", 0, 8, 0, 34, 2, 1, 10),
                    (f"WR1_{tm}", f"Receiver One {tm}", "WR", 0, 0, 0, 0, 9, 6, 78 if wk <= 10 else future_corrupt_yds),
                    (f"WR2_{tm}", f"Receiver Two {tm}", "WR", 0, 0, 0, 0, 6, 4, 48),
                    (f"TE1_{tm}", f"Tight End {tm}", "TE", 0, 0, 0, 0, 5, 4, 42),
                ]
                for pid, name, pos, att, car, py, ry, tgt, rec, rec_y in players:
                    stats_rows.append({
                        "season": 2026,
                        "week": wk,
                        "season_type": "REG",
                        "game_id": gid,
                        "player_id": pid,
                        "player_display_name": name,
                        "player_name": name,
                        "position": pos,
                        "team": tm,
                        "opponent_team": opp,
                        "attempts": att,
                        "passing_yards": py,
                        "passing_air_yards": att * 7.5,
                        "carries": car,
                        "rushing_yards": ry,
                        "targets": tgt,
                        "receptions": rec,
                        "receiving_yards": rec_y,
                        "receiving_air_yards": tgt * 9.0,
                        "wopr": 0.45 if pos == "WR" else 0.25,
                    })
                    snaps_rows.append({
                        "season": 2026,
                        "week": wk,
                        "game_id": gid,
                        "team": tm,
                        "player": name,
                        "offense_pct": 0.78,
                    })

    # Add week 11 out/doubtful report on WR2_H0
    inj_rows.append({
        "season": 2026,
        "week": 11,
        "team": "H0",
        "full_name": "Receiver Two H0",
        "report_status": "Out",
        "practice_status": "Did Not Participate In Practice",
    })

    gp = root / "games.csv"
    sp = root / "stats_2026.csv"
    snp = root / "snaps_2026.csv"
    ip = root / "inj_2026.csv"
    _write_csv(gp, list(games_rows[0].keys()), games_rows)
    _write_csv(sp, list(stats_rows[0].keys()), stats_rows)
    _write_csv(snp, list(snaps_rows[0].keys()), snaps_rows)
    _write_csv(ip, list(inj_rows[0].keys()), inj_rows)
    return gp, [sp], [snp], [ip]


def _fake_scoreboard(kickoff_iso="2026-11-15T18:00:00Z"):
    return {
        "season": {"year": 2026},
        "week": {"number": 11},
        "events": [
            {
                "id": "401900001",
                "date": kickoff_iso,
                "competitions": [
                    {
                        "competitors": [
                            {"homeAway": "home", "team": {"abbreviation": "H0", "displayName": "Home Zero"}},
                            {"homeAway": "away", "team": {"abbreviation": "A0", "displayName": "Away Zero"}},
                        ],
                        "odds": [{"spread": -3.5, "overUnder": 46.5}],
                        "venue": {"indoor": False},
                    }
                ],
            }
        ],
    }


def _fake_sleeper():
    players = {}
    idx = 1
    for tm in ("H0", "A0"):
        for pid, name, pos, inj_st in (
            (f"QB_{tm}", f"Quarterback {tm}", "QB", None),
            (f"RB1_{tm}", f"Runner One {tm}", "RB", None),
            (f"RB2_{tm}", f"Runner Two {tm}", "RB", "Doubtful" if tm == "A0" else None),
            (f"WR1_{tm}", f"Receiver One {tm}", "WR", None),
            (f"WR2_{tm}", f"Receiver Two {tm}", "WR", None),
            (f"TE1_{tm}", f"Tight End {tm}", "TE", None),
        ):
            players[str(idx)] = {
                "player_id": str(idx),
                "gsis_id": pid,
                "full_name": name,
                "team": tm,
                "position": pos,
                "active": True,
                "status": "Active",
                "injury_status": inj_st,
            }
            idx += 1
    return players


def _calibration_doc():
    return {
        "schema": CONF_SCHEMA,
        "model_head": VERSION,
        "trained_through": "2024-season",
        "validation_from": "2025-09-01",
        "validation_through": "2026-01-10",
        "fixed_error_window": WINDOWS,
        "prediction_bin_boundaries": {k: list(v) for k, v in PREDICTED_MEDIAN_BINS.items()},
        "conditional_on_actually_playing": True,
        "not_an_over_under_probability": True,
        "prospectively_calibrated_2026": False,
        "eligible_for_official_bets": False,
        "markets": {
            m: {
                "validation_player_games": 400,
                "confidence_by_projected_median_bin": {
                    str(i): {"n": 100, "within_window_count": 40 + i * 5, "conditional_accuracy_estimate": 0.4 + i * 0.05}
                    for i in range(4)
                },
            }
            for m in WINDOWS
        },
    }


class DummyModel:
    def __init__(self, val):
        self.val = val

    def predict(self, rows):
        return [self.val for _ in rows]


class NflIndependentTests(unittest.TestCase):
    def test_no_hindsight_future_boxscore_cannot_leak_into_pregame_features(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gp1, sp1, snp1, ip1 = _build_synthetic_data(root / "clean", future_corrupt_yds=50)
            gp2, sp2, snp2, ip2 = _build_synthetic_data(root / "corrupt", future_corrupt_yds=9999)
            # Mark week 11 in corrupt as scored so only cutoff barrier blocks it!
            rows = list(csv.DictReader(gp2.open()))
            for r in rows:
                if int(r["week"]) == 11:
                    r["home_score"] = "30"
                    r["away_score"] = "28"
            _write_csv(gp2, list(rows[0].keys()), rows)

            now = dt.datetime(2026, 11, 15, 17, 0, tzinfo=dt.timezone.utc)
            cutoff = dt.datetime(2026, 11, 15, 18, 0, tzinfo=dt.timezone.utc)
            d1, s1 = build_historical_state_and_dataset(gp1, sp1, snp1, ip1, cutoff_utc=cutoff)
            d2, s2 = build_historical_state_and_dataset(gp2, sp2, snp2, ip2, cutoff_utc=cutoff)
            self.assertEqual(len(d1["receiving_yards"]), len(d2["receiving_yards"]))
            self.assertEqual(s1["latest_completed_season_week"], "2026-W10")
            self.assertEqual(s2["latest_completed_season_week"], "2026-W10")
            self.assertEqual(d1["receiving_yards"], d2["receiving_yards"])

    def test_out_and_doubtful_players_blocked_and_contract_enforced(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gp, sp, snp, ip = _build_synthetic_data(root)
            now = dt.datetime(2026, 11, 15, 17, 0, tzinfo=dt.timezone.utc)
            dummies = {
                "rushing_yards": DummyModel(52.4),
                "receiving_yards": DummyModel(64.2),
                "receptions": DummyModel(5.1),
                "passing_yards": DummyModel(241.0),
            }
            with patch("nfl.nfl_independent_model.MIN_TRAIN_ROWS", {m: 5 for m in dummies}), \
                 patch("nfl.nfl_independent_model.fit_gbdt_for_market", side_effect=lambda m, _: dummies[m]):
                doc = generate_nfl_live_forecast(
                    games_path=gp,
                    stats_paths=sp,
                    snap_paths=snp,
                    inj_paths=ip,
                    scoreboard=_fake_scoreboard(),
                    schedule_sha256="a" * 64,
                    schedule_fetched_at=now,
                    sleeper_players=_fake_sleeper(),
                    confidence_calibration=_calibration_doc(),
                    now=now,
                )
            self.assertEqual(doc["schema"], SCHEMA)
            self.assertEqual(doc["model_version"], VERSION)
            self.assertEqual(doc["official_bets"], 0)
            self.assertEqual(doc["games_forecast"], 1)
            names = {p["player"] for p in doc["games"][0]["players"]}
            # WR2_H0 blocked via nflverse Out; RB2_A0 blocked via Sleeper Doubtful
            self.assertNotIn("Receiver Two H0", names)
            self.assertNotIn("Runner Two A0", names)
            self.assertIn("Receiver One H0", names)
            self.assertIn("Quarterback H0", names)
            for p in doc["games"][0]["players"]:
                self.assertFalse(p["active_or_starter_certified"])
                self.assertEqual(set(p["predictions"]), set(p["projection_accuracy_confidence"]))

    def test_post_kickoff_schedule_skipped_and_archive_immutable(self):
        now = dt.datetime(2026, 11, 15, 18, 1, tzinfo=dt.timezone.utc)
        _, _, upcoming = parse_espn_schedule(_fake_scoreboard("2026-11-15T18:00:00Z"), now)
        self.assertEqual(upcoming, [])

        latest = {
            "schema": SCHEMA,
            "generated_at_utc": "2026-11-15T17:20:00Z",
            "games_forecast": 1,
            "players_forecast": 1,
            "rows_forecast": 1,
            "games": [
                {
                    "game_id": "401900001",
                    "players_forecast": 1,
                    "rows_count": 1,
                    "players": [{"player": "Test", "predictions": {"receiving_yards": 55.0}}],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertEqual(write_and_freeze(latest, root / "latest.json", root / "archive"), 1)
            latest["games"][0]["players"][0]["predictions"]["receiving_yards"] = 999.0
            self.assertEqual(write_and_freeze(latest, root / "latest.json", root / "archive"), 0)
            frozen = json.loads((root / "archive/first/401900001.json").read_text())
            self.assertEqual(frozen["games"][0]["players"][0]["predictions"]["receiving_yards"], 55.0)

    def test_confidence_lookup_and_tamper_rejection(self):
        doc = _calibration_doc()
        c = confidence_from_calibration(doc, "receiving_yards", 64.2)
        self.assertEqual(median_bin("receiving_yards", 64.2), 3)
        self.assertEqual(c["window_plus_or_minus"], 10.0)
        self.assertTrue(c["not_over_under_probability"])
        self.assertFalse(c["current_season_calibration_verified"])

        tampered = _calibration_doc()
        tampered["prospectively_calibrated_2026"] = True
        with self.assertRaisesRegex(ValueError, "INVALID_ACCURACY_CALIBRATION"):
            confidence_from_calibration(tampered, "receiving_yards", 64.2)


if __name__ == "__main__":
    unittest.main()
