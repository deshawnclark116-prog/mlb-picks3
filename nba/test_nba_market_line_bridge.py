import datetime as dt,json,math,unittest
from nba.nba_market_line_bridge import (cdf_of,pmf,reweight,over,line_threshold,main_quote,match_event,price_rows,select,settle,strict_window,bind,POLICY)
from nba.nba_parallel_shadow_live import sha,canonical,TRAIN_REF,utc
T=utc("2027-01-02T18:00:00Z")
def game():
    return {"game_id":"7","home":"LA Clippers","away":"Toronto Raptors","home_id":"12","away_id":"28","forecast_at_utc":"2027-01-02T17:35:00Z","tipoff_utc":"2027-01-02T18:00:00Z","rows":[{"player_id":"1","player":"A One","team_id":"12","market":"points","mean":2.8,"p_active":.9,"minutes_mean":30,"mean_basis":"CONDITIONAL_ON_PLAYING","cdf_lattice":{"step":1,"cdf":[.1,.2,.4,.7,1.]}}]}
def parent(g):
    b=canonical({"games":[g]})
    p={"game_id":"7","source_git_sha":"abc","source_document_sha256":sha(b),"source_sha256":sha(canonical(g)),"model_git_sha":TRAIN_REF,"tipoff_utc":g["tipoff_utc"],"source_forecast_at":g["forecast_at_utc"],"generated_at_utc":"2027-01-02T17:37:00Z",
       "rows":[{"pid":"1","player":"A One","team":"12","market":"points","eligible":True,"threshold":3,"raw_mean":2.8,"original_p_active":.9,"estimated_p_active":.99,"V5":.54,"factorized":.99*.67,"history_blend":.99*.7,"uncertainty_proxy":.03}]}
    return b,p
def event():
    e={"leagueID":"NBA","type":"match","status":{"started":False,"ended":False,"finalized":False,"startsAt":"2027-01-02T18:00:00Z"},"teams":{"home":{"names":{"long":"Los Angeles Clippers"},"teamID":"LAC"},"away":{"names":{"long":"Toronto Raptors"},"teamID":"TOR"}},"players":{"P":{"playerID":"P","teamID":"LAC","name":"A One"}},"odds":{}}
    for side in ("over","under"):
        e["odds"][f"points-P-game-ou-{side}"]={"statID":"points","statEntityID":"P","periodID":"game","betTypeID":"ou","sideID":side,"started":False,"ended":False,
             "byBookmaker":{POLICY["book"]:{"overUnder":2.5,"odds":"-110","available":True,"lastUpdatedAt":"2027-01-02T17:38:00Z","closeOverUnder":2.5,"closeOdds":"-110"}}}
    return e
class MarketBridgeTests(unittest.TestCase):
    def test_mass(self):
        c=(.1,.2,.4,.7,1.)
        for target in (0,.15,.6,.99,1):
            d=reweight(c,3,target)
            self.assertAlmostEqual(sum(pmf(d)),1.)
            self.assertTrue(all(x>=0 for x in pmf(d)))
            self.assertAlmostEqual(over(d,2.5),target)
            self.assertTrue(all(over(d,k+.5)>=over(d,k+1.5) for k in range(5)))
        self.assertAlmostEqual(over(c,1.5),.8)
        with self.assertRaises(ValueError):reweight((1.,),1,.8)
        with self.assertRaises(ValueError):line_threshold(3.)
        with self.assertRaises(ValueError):cdf_of({"mean_basis":"CONDITIONAL_ON_PLAYING","cdf_lattice":{"step":1,"cdf":[.2,.1,1.]}})
    def test_bind(self):
        g=game();b,p=parent(g);_,r=bind(b,p,"abc")
        self.assertAlmostEqual(over(r[0]["history_blend"],2.5),.7)
        self.assertAlmostEqual(over(r[0]["factorized"],2.5),.67)
        for bad in (b+b" ",b"{}"):
            with self.assertRaises(ValueError):bind(bad,p,"abc")
        with self.assertRaises(ValueError):bind(b,p,"xyz")
        p["rows"][0]["V5"]=.1
        with self.assertRaises(ValueError):bind(b,p,"abc")
    def test_identity_and_quote(self):
        g=game();e=event();m,why=match_event(g,[e])
        self.assertEqual(m[1],{"12":"LAC","28":"TOR"})
        self.assertEqual(match_event(g,[e,e])[1],"DUPLICATE_EVENT")
        b,p=parent(g);_,r=bind(b,p,"abc");d=T-dt.timedelta(minutes=20)
        rows,c=price_rows(g,r,e,m[1],False,d,d);self.assertEqual(c["PRICED"],1)
        self.assertAlmostEqual(rows[0]["p_market_over"],.5)
        self.assertEqual(select(rows,{"1":"AVAILABLE"})["selections"][0]["side"],"OVER")
        self.assertEqual(select(rows,{"1":"QUESTIONABLE"})["selected"],0)
        r=rows[0].copy();r["p_over_history_blend"]=.29
        self.assertEqual(select([r],{"1":"AVAILABLE"})["selections"][0]["side"],"UNDER")
        e["status"]["startsAt"]="2027-01-02T18:05:00Z"
        self.assertEqual(match_event(g,[e])[1],"TEAM_MATCH_TIME_CONFLICT")
    def test_gates(self):
        e=event();d=T-dt.timedelta(minutes=20)
        self.assertIsNotNone(main_quote(e,"P","points",False,d,d)[0])
        self.assertEqual(main_quote(e,"P","points",False,d,T)[1],"INVALID_QUOTE_TIMING")
        u=e["odds"]["points-P-game-ou-under"]["byBookmaker"][POLICY["book"]]
        u["overUnder"]=3.5
        self.assertEqual(main_quote(e,"P","points",False,d,d)[1],"MISMATCHED_SIDE_LINES")
        u["overUnder"]=2.5;u["lastUpdatedAt"]="2027-01-02T17:00:00Z"
        self.assertEqual(main_quote(e,"P","points",False,d,d)[1],"STALE_OR_ASYNC_QUOTE")
        self.assertEqual(strict_window(T-dt.timedelta(minutes=25),T),"late")
        self.assertEqual(strict_window(T-dt.timedelta(minutes=120),T),"early")
        self.assertIsNone(strict_window(T,T))
        self.assertEqual(settle(0,False,.5,"UNDER"),("VOID_DNP",None))
        self.assertEqual(settle(0,True,.5,"UNDER"),("PLAYED",1))
        self.assertEqual(settle(None,True,.5,"UNDER"),("UNRESOLVED",None))
if __name__=="__main__":unittest.main()
