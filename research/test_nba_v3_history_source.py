import datetime as dt,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from nba.nba_v3_history_source import prior_eastern_day,collect_complete_current,scoreboard_pending,verify_box,history_summary,freshness_gate
ASOF=dt.datetime.fromisoformat("2026-12-24T00:49:05+00:00")
DAY=dt.date(2026,12,22)
def raw(final):
    status={"type":{"completed":final,"name":"STATUS_FINAL" if final else "STATUS_IN_PROGRESS"}}
    teams=[{"homeAway":"home","team":{"id":"23"},"score":"100"},
           {"homeAway":"away","team":{"id":"6"},"score":"90"}]
    return {"events":[{"id":"123","date":"2026-12-23T01:00:00Z","season":{"type":2,"year":2027},
                      "competitions":[{"status":status,"competitors":teams}]}]}
class HistorySourceTest(unittest.TestCase):
    def test_utc_midnight_is_still_previous_eastern_evening(self):
        self.assertEqual(ASOF.date()-dt.timedelta(days=1),dt.date(2026,12,23))
        self.assertEqual(prior_eastern_day(ASOF),DAY)
    def test_premature_nonfinal_cache_is_refetched(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/"20261222.json"
            p.write_text(json.dumps({"schema":"NBA_COMPLETE_EASTERN_SCOREBOARD_CACHE_V1",
                "provider_day":str(DAY),"retrieved_at_utc":"2026-12-23T00:30:00Z","raw":raw(False)}))
            self.assertEqual(scoreboard_pending(raw(False)),["123"])
            games,receipt=collect_complete_current(DAY,DAY,root,ASOF,fetcher=lambda day:(str(day),raw(True)))
            self.assertEqual(receipt["refetched_days"],1)
            self.assertEqual([g["game_id"] for g in games],["123"])
    def test_refuses_nonfinal_refresh(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError,"PRIOR_DAY_GAMES_NOT_FINAL"):
                collect_complete_current(DAY,DAY,Path(d),ASOF,fetcher=lambda day:(str(day),raw(False)))
    def test_wrong_season_is_not_current_history(self):
        r=raw(True);r["events"][0]["season"]["year"]=2026
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError,"WRONG_OR_MISSING_SEASON_YEAR"):
                collect_complete_current(DAY,DAY,Path(d),ASOF,fetcher=lambda day:(str(day),r))
    def test_freshness_lag_and_prior_season_guard(self):
        seq=[{"game_id":str(i),"start_utc":f"2026-12-{i+10}T02:00:00Z","home_id":"23","away_id":"6"} for i in range(3)]
        f=freshness_gate(seq,seq,{"0":[]},{"1":"bad","2":"bad"})
        self.assertEqual(f["status"],"ALERT")
        self.assertEqual(f["max_team_lag_completed_games"],2)
        self.assertEqual(f["quarantined_team_ids"],["23","6"])
        self.assertEqual(f["current_season_share"],1)
        with self.assertRaisesRegex(ValueError,"NON_CURRENT_SEASON"):
            freshness_gate(seq,seq+[{"game_id":"old"}],{"0":[]},{})
    def test_final_summary_reconciliation(self):
        g={"game_id":"123","home_id":"23","away_id":"6","home_points":100,"away_points":90}
        h={"header":{"id":"123","competitions":[{"status":{"type":{"completed":True}}}]}}
        good=[{"team_id":"23","points":20}]*5+[{"team_id":"6","points":18}]*5
        with patch("nba.nba_v3_history_source.parse_final_boxscore",return_value=(good,{})):
            self.assertEqual(verify_box(h,g),good)
        with patch("nba.nba_v3_history_source.parse_final_boxscore",return_value=(good[:-1],{})):
            with self.assertRaisesRegex(ValueError,"INCOMPLETE_FINAL_BOX"):verify_box(h,g)
        h["header"]["competitions"][0]["status"]["type"]["completed"]=False
        with self.assertRaisesRegex(ValueError,"SUMMARY_NOT_FINAL"):verify_box(h,g)
if __name__=="__main__":unittest.main()
