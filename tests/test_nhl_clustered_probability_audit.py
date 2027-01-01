import unittest
from nhl_clustered_probability_audit import audit

def sample():
    rows=[]
    for h in ["T24H","T90"]:
        for k in range(1,6):
            rows.append({"game_id":"1","player_id":"a","source_horizon":h,"milestone_shots":k,
                         "probability_pre_tip":.9-.1*k,"actual_sog":2,"result":"HIT" if k<=2 else "MISS"})
    return {"schema":"NHL_V2_PROSPECTIVE_SHOT_PROBABILITY_GRADE_V1","graded_at_utc":"2026-12-30",
            "predicted_vs_actual":rows,"firstseen_independent_player_forecasts":2,
            "verified_milestone_outcomes":10,"unverified_milestone_outcomes":0,"original_milestone_predictions":10}
class ClusterTests(unittest.TestCase):
    def test_two_horizons_one_player_game(self):
        d=audit(sample());self.assertEqual(d["unique_player_games"],1);self.assertEqual(d["player_game_horizon_clusters"],2)
        self.assertEqual(d["paired_T90_minus_T24H"]["n"],1)
        self.assertEqual(d["paired_T90_minus_T24H"]["brier"]["mean"],0)
        self.assertIsNone(d["paired_T90_minus_T24H"]["brier"]["game_cluster_se"])
    def test_duplicate_threshold_fails(self):
        d=sample();d["predicted_vs_actual"][0]["milestone_shots"]=2
        with self.assertRaises(ValueError):audit(d)
    def test_conflicting_cross_horizon_actual_fails(self):
        d=sample()
        for r in d["predicted_vs_actual"][5:]:
            r["actual_sog"]=3;r["result"]="HIT" if r["milestone_shots"]<=3 else "MISS"
        with self.assertRaises(ValueError):audit(d)
if __name__=="__main__": unittest.main()
