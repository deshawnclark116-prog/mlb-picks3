import unittest
import numpy as np
from nba.nba_lineup_role_research import RoleHistory
class RoleTest(unittest.TestCase):
    def test_missing_creator_and_spacer(self):
        h=RoleHistory([])
        h.team["t"]=[{"a":np.array([30,9,1]),"b":np.array([30,1,9])}]*10
        x=h.profile("t",["a","b"],[[True,True],[False,True],[True,False]])
        np.testing.assert_allclose(x[0],0)
        self.assertAlmostEqual(x[1,1,0],.9)
        self.assertAlmostEqual(x[2,0,1],.9)
    def test_absent_outside_candidate_roster(self):
        h=RoleHistory([])
        h.team["t"]=[{"a":np.array([30,9,1]),"b":np.array([30,1,9])}]*10
        x=h.profile("t",["b"],[[True]])
        self.assertAlmostEqual(x[0,0,0],.9)
