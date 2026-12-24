import copy,datetime as dt,unittest
from research.test_nba_shared_availability import fixtures,NOW,TIP
from nba.nba_shared_availability import build_snapshot
from nba.nba_points_eval_contract import empirical,parametric
from research.nba_shared_live_smoke import make_game_receipt
class LiveReceiptTests(unittest.TestCase):
    def fixture(self):
        e=build_snapshot(**fixtures());docs={};times={}
        for i,m in enumerate(("V3","V4","V5")):
            at=NOW+dt.timedelta(minutes=2*i)
            times[m]={"started":(at-dt.timedelta(seconds=1)).isoformat(),"completed":(at+dt.timedelta(seconds=10)).isoformat()}
            row={"game_id":"123","player_id":"101","team_id":"23","market":"points","player":"Active Player",
                 "reported_status":"ACTIVE","p_active":.8,"mean":16 if m=="V3" else 20,
                 "cdf_lattice":{"cdf":[0.2 if m=="V3" else 0.0]*10+[.6 if m=="V3" else .5]*20+[1]*32},
                 "eval_conditional_minutes_mean":30,
                 "points_evaluation":parametric(20,.12) if m=="V4" else empirical([10,20,30])}
            docs[m]={"shared_availability_sha256":e["sha256"],"games":[{"game_id":"123","home_id":"23","away_id":"6",
                "tipoff_utc":TIP,"forecast_at_utc":at.isoformat(),"rows":[row]}]}
        past=[{"game_id":str(i),"season_type":2,"date":(NOW-dt.timedelta(days=i+1)).isoformat(),
               "players":[{"id":"101","min":20,"pts":15}]} for i in range(10)]
        return e,docs,times,past
    def test_strict_receipt(self):
        e,d,t,p=self.fixture();r=make_game_receipt(e,d,t,p,"123",NOW+dt.timedelta(minutes=5),{})
        self.assertEqual(r["cards"]["E2half"][0]["targets"]["E2half"],21)
        self.assertEqual(r["cards"]["E3"][0]["targets"]["E3"],16)
        self.assertEqual(r["cards"]["E3"][0]["minutes_group"],"increase_ge4")
        self.assertEqual(r["coverage"]["points_all3_75"],1)
    def test_late_completion_rejects(self):
        e,d,t,p=self.fixture();t["V5"]["completed"]="2026-12-24T02:46:00+00:00"
        with self.assertRaisesRegex(ValueError,"STRICT_PRETIP"):make_game_receipt(e,d,t,p,"123",dt.datetime.fromisoformat("2026-12-24T02:46:01+00:00"),{})
    def test_inherited_wrong_points_distribution_rejects(self):
        e,d,t,p=self.fixture();d["V4"]["games"][0]["rows"][0]["points_evaluation"]=empirical([10,20,30])
        with self.assertRaisesRegex(ValueError,"WRONG_NATIVE"):make_game_receipt(e,d,t,p,"123",NOW+dt.timedelta(minutes=5),{})
    def test_snapshot_mismatch_rejects(self):
        e,d,t,p=self.fixture();d["V5"]["shared_availability_sha256"]="0"*64
        with self.assertRaisesRegex(ValueError,"HASH_MISMATCH"):make_game_receipt(e,d,t,p,"123",NOW+dt.timedelta(minutes=5),{})
if __name__=="__main__":unittest.main()
