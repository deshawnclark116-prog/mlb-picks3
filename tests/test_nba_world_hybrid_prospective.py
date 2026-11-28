import unittest
from nba_world.hybrid_prospective import combine
class HybridTests(unittest.TestCase):
    def test_combines_same_event_unconditional_not_conditional(self):
        a={"player_id":"1","team_id":"2","market":"three_pointers_made","name":"A","conditional_reach_1_to_K":[.8,.4],"p_active":.8,"projection":1.,"conditional_minutes":20.,"candidate":True,"own_target":1}
        b={**a,"conditional_reach_1_to_K":[.9,.5],"p_active":.9,"projection":1.}
        x=combine(a,b,"blend")
        self.assertAlmostEqual(x["own_target_probability"],(.8*.8+.9*.9)/2)
        self.assertAlmostEqual(x["conditional_reach_1_to_K"][0]*x["p_active"],x["own_target_probability"])
        self.assertAlmostEqual(combine(a,b,"routed")["own_target_probability"],.81)
    def test_no_new_eligibility(self):
        a={"player_id":"1","team_id":"2","market":"three_pointers_made","name":"A","conditional_reach_1_to_K":[.8,.4],"p_active":.8,"projection":1.,"conditional_minutes":20.,"candidate":True,"own_target":1}
        self.assertFalse(combine(a,{**a,"candidate":False},"blend")["candidate"])
