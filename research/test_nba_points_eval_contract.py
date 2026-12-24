import unittest,math
from nba.nba_points_eval_contract import empirical,parametric,score
class PointsTailTests(unittest.TestCase):
    def test_exact_empirical_and_cap_are_different(self):
        p=empirical([5,60,70,100])
        self.assertEqual(len(p["cdf_0_to_59"]),60)
        self.assertEqual(p["p_ge_60"],.75)
        self.assertEqual(p["pmf_counts"],[[5,1],[60,1],[70,1],[100,1]])
        x=score(p,80)
        self.assertGreater(x["crps_full"],x["crps_capped60"])
        self.assertEqual(x["tail_error_upper_bound"],0)
        # Exact finite CRPS compared directly to E|X-y| - 1/2 E|X-X'|.
        xs=[5,60,70,100];y=80
        exact=sum(abs(a-y) for a in xs)/4-.5*sum(abs(a-b) for a in xs for b in xs)/16
        self.assertAlmostEqual(x["crps_full"],exact)
    def test_parametric_tail_bound(self):
        for a in [0,.12,.5]:
            p=parametric(45,a);z=score(p,75)
            self.assertGreater(p["p_ge_60"],0)
            self.assertLessEqual(z["tail_error_upper_bound"],1e-9)
            self.assertGreater(z["crps_full"],z["crps_capped60"])
            self.assertAlmostEqual(p["cdf_0_to_59"][-1]+p["p_ge_60"],1)
    def test_refuse_noninteger_and_empty(self):
        for vals in [[],[1.5],[0,-1]]:
            with self.assertRaises(ValueError):empirical(vals)
if __name__=="__main__":unittest.main()
