import copy,datetime as dt,unittest
from research import test_nba_shared_live_smoke as fixtures
from research.nba_shared_live_smoke import make_game_receipt
from research.nba_history_crossover import compare_game
class HistoryCrossoverTests(unittest.TestCase):
    def fixture(self):
        e,d,t,p=fixtures.LiveReceiptTests().fixture()
        for m,x in d.items():
            x["model_version"]=m
            x["research_history_source_audit"]={"collector":"FIXED"}
            x["games"][0]["seed_source_sha256"]="test_seed"
            x["games"][0]["source_roster"]={"23":[{"player_id":"101"}],"6":[]}
        h1=copy.deepcopy(d);h1["V3"]["games"][0]["rows"][0]["p_active"]=.6
        h1["V3"]["research_history_source_audit"]={"collector":"LEGACY"}
        r1=make_game_receipt(e,h1,t,p,"123",fixtures.NOW+dt.timedelta(minutes=5),{})
        r2=make_game_receipt(e,d,t,p,"123",fixtures.NOW+dt.timedelta(minutes=5),{})
        return e,h1,d,r1,r2,p
    def test_fixed_target_and_gap_changes(self):
        e,a,b,r1,r2,p=self.fixture()
        out=compare_game("123",a,b,r1,r2,p,e,{"101":("2026-04-01","6")})
        self.assertEqual(out["rows_by_model"]["V3"]["matched_rows"],1)
        row=out["rows_by_model"]["V3"]["rows"][0]
        self.assertEqual(row["fixed_external_target"]["target"],16)
        self.assertEqual(out["v5_participation_gap"]["V3"]["resolved_ge10pp"],1)
        self.assertTrue(row["team_changed_since_prior_season"])
    def test_reject_seed_or_roster_change(self):
        e,a,b,r1,r2,p=self.fixture()
        b["V3"]["games"][0]["seed_source_sha256"]="new"
        with self.assertRaisesRegex(ValueError,"CLOCK_OR_SEED_CHANGED"):compare_game("123",a,b,r1,r2,p,e)
        b["V3"]["games"][0]["seed_source_sha256"]="test_seed"
        b["V3"]["games"][0]["source_roster"]["6"].append({"player_id":"999"})
        with self.assertRaisesRegex(ValueError,"ROSTER_CHANGED"):compare_game("123",a,b,r1,r2,p,e)
if __name__=="__main__":unittest.main()
