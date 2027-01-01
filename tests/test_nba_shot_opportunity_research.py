import unittest
import numpy as np
from nba.nba_shot_opportunity_research import shooting_draws,sample_crps,sample_probability,ShootingHistory
class ShotTests(unittest.TestCase):
    def test_draw_budgets_and_scoring_identity(self):
        m=np.array([[48,48,48,48,48,0],[0,48,48,48,48,48]])
        b=np.array([[50,35,22],[54,30,19]])
        par=[(np.array([.2,.1,.1]),np.array([25.,12.,15.]),np.array([25.,18.,5.]))]*6
        out=shooting_draws(m,b,par,7,2)
        self.assertTrue(np.array_equal(out["attempts"].sum(axis=1),np.repeat(b,2,axis=0)))
        self.assertTrue(np.all(out["points"][~out["active"]]==0))
        self.assertTrue(np.all(out["points"]>=3*out["three_pointers_made"]))
        self.assertEqual(sample_crps([3,3],3),0.)
        self.assertAlmostEqual(sample_probability([0,1,2,3],2),.5)
if __name__=="__main__":unittest.main()
