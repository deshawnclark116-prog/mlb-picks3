import copy
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from nba.nba_live_injury_source import SCHEMA, URL
from nba.nba_v5_official_injuries import norm
from nba.nba_shared_availability import (build_snapshot, validate_envelope,
    validate_parent, v3_statuses, v5_receipts, game_states, write_once)

NOW=dt.datetime.fromisoformat("2026-12-24T00:50:00+00:00")
STAMP="2026-12-24T00:49:00+00:00"
PUB="2026-12-24T00:45:00+00:00"
TIP="2026-12-24T03:00:00+00:00"
RURL="https://ak-static.cms.nba.com/test.pdf"

def fixtures():
    roster={"games":[{"game_id":"123","tipoff_utc":TIP,"home":"Sacramento Kings",
        "away":"Dallas Mavericks","home_id":"23","away_id":"6","rows":[
          {"team_id":"23","player_id":"100","player":"Test Player"},
          {"team_id":"23","player_id":"101","player":"Active Player"},
          {"team_id":"6","player_id":"200","player":"Unknown Player"},
          {"team_id":"6","player_id":"201","player":"ESPN Out"}]}]}
    official={"schema":"NBA_OFFICIAL_INJURY_REPORT_SNAPSHOT_V1",
        "source_kind":"NBA_OFFICIAL_PDF_PREGAME_STATUS","published_at_utc":PUB,
        "captured_at_utc":STAMP,"source_sha256":"a"*64,"report_url":RURL,
        "absence_from_report_does_not_mean_healthy":True,"game_active_roster_certified":False,
        "reports":[{"matchup":"DAL@SAC","team_abbr":"SAC",
           "normalized_player":norm("Test Player"),"status":"OUT","reason":"G League - Two-Way"}]+[
           {"matchup":"DAL@SAC","team_abbr":"SAC","normalized_player":norm("Unmatched "+str(i)),
               "status":"QUESTIONABLE","reason":"synthetic"} for i in range(4)]}
    espn={"schema":SCHEMA,"source_url":URL,"captured_at_utc":STAMP,
          "source_sha256":"b"*64,"source_status":"ESPN_REPORTED_NOT_OFFICIAL_NBA_INJURY_CERTIFICATION",
          "absence_from_report_does_not_mean_active":True,"roster_active_status_certified":False,
          "official_bets":0,"injuries":[{"team_id":"6","player_id":"201",
            "source_reported_status":"OUT","source_entry_date_utc":PUB,
            "game_specific_status_certified":False,"official_active_or_inactive_certified":False}]}
    confirmed={"123":[{"team_id":"23","player_id":"101","status":"ACTIVE",
        "independently_verified":True,"published_at_utc":STAMP,"source_url":"https://example.test/lineup"}]}
    return {"roster_doc":roster,"espn_snapshot":espn,"official_snapshot":official,"confirmed":confirmed,"freeze_at":NOW}

def parent(e):
    return {"shared_availability_sha256":e["sha256"],"games":[{"game_id":"123","rows":[
        {"team_id":"23","player_id":"100","reported_status":"OUT","p_active":0.0},
        {"team_id":"23","player_id":"101","reported_status":"ACTIVE","p_active":1.0},
        {"team_id":"6","player_id":"201","reported_status":"OUT","p_active":0.0}]}]}

class SharedAvailabilityTest(unittest.TestCase):
    def test_all_adapters_hard_out_unknown_confirmed(self):
        e=build_snapshot(**fixtures())
        p=validate_parent(e,parent(e),NOW)
        self.assertEqual(game_states(p,"123"),({"100","201"},{"101"}))
        self.assertEqual({r["player_id"]:r["status"] for r in v3_statuses(e,"123","23",NOW)},
                         {"100":"OUT","101":"ACTIVE"})
        receipt=v5_receipts(e,parent(e),NOW)["123"]["reports"]
        self.assertEqual({r["player_id"] for r in receipt},{"100","201"})
        self.assertEqual(next(r["reason"] for r in receipt if r["player_id"]=="100"),"G League - Two-Way")
        self.assertEqual(next(r["resolved_status"] for r in p["rows"] if r["player_id"]=="200"),"UNKNOWN")
    def test_hash_tamper_and_parent_missing(self):
        e=build_snapshot(**fixtures()); bad=copy.deepcopy(e);bad["payload"]["rows"][0]["hard_out"]=False
        with self.assertRaisesRegex(ValueError,"HASH_MISMATCH"):validate_envelope(bad,consumer_asof=NOW)
        par=parent(e);del par["shared_availability_sha256"]
        with self.assertRaisesRegex(ValueError,"PARENT_HASH_MISSING"):validate_parent(e,par,NOW)
    def test_hard_out_is_not_a_forecast(self):
        e=build_snapshot(**fixtures());par=parent(e);par["games"][0]["rows"][0]["p_active"]=.22
        with self.assertRaisesRegex(ValueError,"HARD_OUT_VIOLATION"):validate_parent(e,par,NOW)
    def test_future_stale_and_cutoff(self):
        f=fixtures();f["official_snapshot"]["captured_at_utc"]="2026-12-24T00:51:00+00:00"
        with self.assertRaisesRegex(ValueError,"STALE_OR_UNTRUSTED"):build_snapshot(**f)
        f=fixtures();f["official_snapshot"]["published_at_utc"]="2026-12-23T20:00:00+00:00"
        with self.assertRaisesRegex(ValueError,"STALE_OR_UNTRUSTED"):build_snapshot(**f)
        f=fixtures();f["roster_doc"]["games"][0]["tipoff_utc"]="2026-12-24T01:04:59+00:00"
        with self.assertRaisesRegex(ValueError,"AFTER_CUTOFF"):build_snapshot(**f)
    def test_official_conflict(self):
        f=fixtures();f["confirmed"]["123"][0]["player_id"]="100"
        with self.assertRaisesRegex(ValueError,"CONFIRMED_ACTIVE_OFFICIAL_OUT_CONFLICT"):build_snapshot(**f)
    def test_forecast_identity_not_in_source(self):
        e=build_snapshot(**fixtures());par=parent(e);par["games"][0]["rows"][0]["player_id"]="999"
        with self.assertRaisesRegex(ValueError,"FORECAST_IDENTITY_NOT_IN_SOURCE_ROSTER"):
            validate_parent(e,par,NOW)
    def test_player_cannot_be_on_both_teams(self):
        f=fixtures();f["roster_doc"]["games"][0]["rows"].append(
             {"team_id":"6","player_id":"100","player":"Test Player"})
        with self.assertRaisesRegex(ValueError,"PLAYER_ON_BOTH_TEAMS"):build_snapshot(**f)
    def test_write_once(self):
        e=build_snapshot(**fixtures())
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"receipt.json";write_once(path,e)
            with self.assertRaises(FileExistsError):write_once(path,e)
    def test_consumer_cannot_precede_snapshot(self):
        e=build_snapshot(**fixtures())
        with self.assertRaisesRegex(ValueError,"SOURCE_AFTER_CONSUMER"):
            validate_envelope(e,consumer_asof=NOW-dt.timedelta(seconds=1))

if __name__=="__main__":
    unittest.main()
