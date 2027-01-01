import datetime as dt
import json
import unittest
from nba.nba_ranker5_excess import *
class Rank5(unittest.TestCase):
    def setUp(self):
        self.row=dict(pid="123",player="A",team="1",market="points",threshold=10,estimated_p_active=.8,factorized=.48,uncertainty_proxy=.02,eligible=True)
        self.base=dict(p_base_over=.48,baseline_kind=POLICY["base_mode"])
    def test_dnp_partition(self):
        over,under=candidate(self.row,self.base)
        self.assertAlmostEqual(over["p_hit_if_play"],.6)
        self.assertAlmostEqual(under["p_hit_if_play"],.4)
        self.assertAlmostEqual(over["p_hit_full_intent"]+under["p_hit_full_intent"],.8)
        self.assertEqual(settle(under,{"played":False})["full_intent_hit"],0)
        self.assertIsNone(settle(under,{"played":False})["played_only_hit"])
        self.assertIsNone(settle(over,None)["full_intent_hit"])
        self.assertEqual(settle(over,{"played":True,"actual":10})["played_only_hit"],1)
        self.assertEqual(settle(under,{"played":True,"actual":10})["played_only_hit"],0)
        self.assertEqual(settle(under,{"played":True,"actual":9})["played_only_hit"],1)
    def test_caps(self):
        rows=[]
        for i,m in enumerate(["points","points","points","assists","rebounds","three_pointers_made"]):
            rows+=candidate({**self.row,"pid":str(i),"market":m},self.base)
        rows+=candidate({**self.row,"pid":"0","market":"assists"},self.base)
        out=select(rows)
        self.assertEqual(len(out),4)
        self.assertEqual(len({x["pid"] for x in out}),4)
        self.assertLessEqual(max(collections.Counter(x["market"] for x in out).values()),2)
        self.assertTrue(all(x["rank_score"]>0 for x in out))
        self.assertEqual(select(candidate(self.row,dict(p_base_over=.6,baseline_kind=POLICY["base_mode"]))),[])
    def test_baseline_cut(self):
        def z(day,actual):return dict(day=day,actual=actual,minutes=20)
        hist={("123","points"):[z("2026-12-30",11),z("2026-12-31",100)],("peer","points"):[z("2026-12-29",9)]*12,("peer2","points"):[z("2026-12-29",11)]*12}
        b=empirical(baselines(hist,"2026-12-30"),"123","points",10)
        self.assertEqual(b["player_n"],1);self.assertEqual(b["peer_n"],24)
        self.assertGreater(b["p_base_over"],.5);self.assertLess(b["p_base_over"],.6)
    def test_quotes(self):
        t=utc("2027-01-02T22:00:00Z");g=dict(game_id="g",tipoff_utc="2027-01-02T23:00:00Z")
        q=dict(authorization_ref="licensed",game_id="g",player_id="123",market="points",line=9.5,book="book",provider="feed",provider_event_id="ev",provider_player_id="p",source_sha256="a"*64,
            quote_utc="2027-01-02T21:58:00Z",captured_utc="2027-01-02T21:59:00Z",event_start_utc=g["tipoff_utc"],over_decimal=1.91,under_decimal=1.91)
        self.assertIsNone(market_quote(q,self.row,g,t,()))
        good=market_quote(q,self.row,g,t,("licensed",));self.assertAlmostEqual(good["p_base_over"],.5)
        for corrupt in (dict(line=10.5),dict(player_id="other"),dict(under_decimal=None),dict(quote_utc="2027-01-02T22:01:00Z"),dict(quote_utc="2027-01-02T21:00:00Z"),dict(event_start_utc="2027-01-02T23:01:00Z")):
            self.assertIsNone(market_quote({**q,**corrupt},self.row,g,t,("licensed",)))
if __name__=="__main__":unittest.main()
