import unittest
import numpy as np
from nba.nba_cps_roster_research import conditional_marginals,tilt_roster,sample_roster
class CPSTests(unittest.TestCase):
    def test_tilt(self):
        p=[1,1,1,.8,.8,.7,.6,.3]
        r=sample_roster(p,1)
        self.assertIsNotNone(r)
        self.assertTrue(r["passes_half_pp"])
        self.assertTrue(np.all(r["active"].sum(axis=1)>=5))
    def test_impossible(self):
        self.assertIsNone(tilt_roster([1,1,1,.2,.2,.2]))
    def test_fixed_size(self):
        p=[1,1,1,1,.4,.3,.3,0]
        r=sample_roster(p,2)
        self.assertTrue(np.all(r["active"].sum(axis=1)==5))
        self.assertTrue(r["passes_half_pp"])
    def test_independent(self):
        r=sample_roster([1,1,1,1,1,.01,.8],3)
        self.assertTrue(r["passes_half_pp"])
