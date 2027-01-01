import unittest
from nba.nba_hierarchical_rotation_research import allocate,preview,survival,rate,MARKETS,minute_features
class RotationTests(unittest.TestCase):
    def test_budget_and_caps(self):
        a=allocate([30]*10,[48]*10)
        self.assertAlmostEqual(sum(a),240)
        self.assertTrue(all(x<=48 for x in a))
        self.assertIsNone(allocate([10]*4,[48]*4))
    def test_preview_independent_of_incumbent_means_and_redistribution(self):
        rows=[]
        for team in ("A","B"):
            for i in range(10):
                for m in MARKETS:
                    rows.append({"team_id":team,"player_id":team+str(i),"market":m,
                        "mean_basis":"CONDITIONAL_ON_PLAYING","p_active":1.,"mean":999.,
                        "minutes_mean":999.,"starter_evidence":"CONFIRMED_STARTER" if i<5 else ""})
        g={"rows":rows}
        a,err=preview(g,{})
        self.assertIsNone(err)
        for t in ("A","B"):
            self.assertAlmostEqual(sum(a[(t+str(i),"points")]["expected_regulation_minutes"] for i in range(10)),240)
        for r in rows:r["mean"]=0;r["minutes_mean"]=0
        self.assertEqual(preview(g,{})[0],a)
        for r in rows:
            if r["player_id"]=="A0":r["p_active"]=0
        b,_=preview(g,{})
        self.assertEqual(b[("A0","points")]["expected_regulation_minutes"],0)
        self.assertGreater(b[("A1","points")]["expected_regulation_minutes"],a[("A1","points")]["expected_regulation_minutes"])
    def test_learned_features_do_not_read_incumbent(self):
        r={"p_active":.9,"starter_evidence":"CONFIRMED_STARTER","mean":30,"minutes_mean":31}
        before=minute_features([],r,{"p":r})
        r["mean"]=999;r["minutes_mean"]=999
        self.assertEqual(before,minute_features([],r,{"p":r}))
    def test_distribution_monotonic_and_unrounded(self):
        self.assertEqual(survival(0,4,1),0)
        self.assertTrue(all(survival(.27,3,k)>=survival(.27,3,k+1) for k in range(1,12)))
        self.assertGreater(survival(.27,3,1),0)
        self.assertGreater(rate([], "three_pointers_made"),0)
class ScenarioTests(unittest.TestCase):
    def test_each_realized_roster_conserves_minutes(self):
        from nba.nba_rotation_scenario_evidence import scenario_allocations
        import numpy as np
        s=scenario_allocations([30]*6+[14]*4,[1]*6+[.35]*4,123,128)
        self.assertEqual(s["accepted"],128)
        self.assertTrue(np.allclose(s["minutes"].sum(axis=1),240))
        self.assertTrue(np.all(s["minutes"][~s["active"]]==0))
        self.assertTrue(np.all(s["minutes"]<=48))
        self.assertIsNone(scenario_allocations([20]*4,[1]*4,123,8))
    def test_mixture_and_crps(self):
        from nba.nba_rotation_scenario_evidence import mixture_probability,count_crps,crps_cdf
        a=mixture_probability([5,25],8,10)
        self.assertAlmostEqual(a,(mixture_probability([5],8,10)+mixture_probability([25],8,10))/2)
        self.assertEqual(crps_cdf([0,0,1],2),0)
        self.assertGreater(count_crps([0],8,3),0)
if __name__=="__main__":unittest.main()
