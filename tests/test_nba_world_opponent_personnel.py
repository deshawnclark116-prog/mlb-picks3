import unittest, numpy as np
from nba_world.opponent_personnel import Personnel,intervention_check
from nba_world.distribution import RoleState
class PersonnelTests(unittest.TestCase):
    def test_opponent_roster_changes_features(self):
        h=RoleState();p=Personnel()
        g={"game_id":"1","date":"2025-01-01T12:00:00Z","home":{"id":"1"},"away":{"id":"2"},"players":[]}
        roster={"1":["11","12","13","14","15","16"],"2":["21","22","23","24","25","26"]}
        self.assertTrue(intervention_check(g,h,p,roster,"16"))
    def test_no_future_player_data(self):
        h=RoleState();p=Personnel()
        a=p.context(h,"1",["11","12"])
        self.assertTrue(np.all(np.isfinite(a)))
        self.assertEqual(p.audit["team_residuals"],0)
