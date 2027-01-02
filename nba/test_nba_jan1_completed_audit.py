import unittest,copy
from nba.nba_jan1_completed_audit import matched_close,terminal,analyze,market_audit,teammap
class Contract(unittest.TestCase):
    def fixture(self):
        odds={}
        for side in ("over","under"):
            odds["points-P-game-ou-"+side]={"statID":"points","statEntityID":"P","periodID":"game","betTypeID":"ou","sideID":side,
                "byBookmaker":{"draftkings":{"closeOverUnder":"9.5","closeOdds":"-110","overUnder":"10.5","odds":"-110"}}}
        return {"odds":odds},{"market":"points","threshold":10}
    def test_exact_close(self):
        e,r=self.fixture();self.assertAlmostEqual(matched_close(e,r,"P"),.5)
        q=e["odds"]["points-P-game-ou-under"]["byBookmaker"]["draftkings"]
        q["closeOverUnder"]="10.5";self.assertIsNone(matched_close(e,r,"P"))
        q["altLines"]=[{"closeOverUnder":"9.5","closeOdds":"-110"}];self.assertAlmostEqual(matched_close(e,r,"P"),.5)
        q["altLines"].append({"closeOverUnder":"9.5","closeOdds":"-120"});self.assertIsNone(matched_close(e,r,"P"))
    def test_no_current_price_substitution(self):
        e,r=self.fixture();q=e["odds"]["points-P-game-ou-under"]["byBookmaker"]["draftkings"]
        q["overUnder"]="9.5";del q["closeOdds"];self.assertIsNone(matched_close(e,r,"P"))
    def test_settlement_conflict(self):
        a={"played":True,"actual":0,"minutes_actual":18};b=dict(a,actual=1)
        with self.assertRaises(ValueError):terminal(a,b)
        self.assertEqual(terminal(a,a)["actual"],0)
        self.assertIsNone(terminal(None,None))
    def test_disabled(self):
        def fail(*args):self.fail("unexpected HTTP request")
        self.assertEqual(market_audit([],"test",False,fail)["requests"],0)
    def test_team_match(self):
        g={"home_id":"1","away_id":"2"};f={"home":"Boston Celtics","away":"Utah Jazz"}
        e={"teams":{"home":{"teamID":"H","names":{"long":"Boston Celtics"}},"away":{"teamID":"A","names":{"long":"Utah Jazz"}}}}
        self.assertEqual(teammap(g,f,e),{"1":"H","2":"A"})
        e["teams"]["away"]["names"]["long"]="Other";self.assertIsNone(teammap(g,f,e))
if __name__=="__main__":unittest.main()
