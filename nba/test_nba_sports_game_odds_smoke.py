import copy,datetime as dt,unittest
from nba.nba_parallel_shadow_live import utc
from nba.nba_sports_game_odds_smoke import run,limits,permits_one,inspect_event,SafeFailure,WINDOWS

def quota(used=0):
    q={w:{"max-requests":"unlimited","max-entities":"unlimited"} for w in WINDOWS}
    q["per-minute"].update({"max-requests":10,"current-requests":0})
    q["per-month"].update({"max-entities":2500,"current-entities":used})
    return {"success":True,"data":{"isActive":True,"tier":"amateur","rateLimits":q,"keyID":"DO_NOT_PRINT","email":"DO_NOT_PRINT"}}
T=utc("2027-01-02T20:00:00Z")
def event():
    o={}
    for side in ("over","under"):
        o["points-P-game-ou-"+side]={"statID":"points","statEntityID":"P","periodID":"game","betTypeID":"ou","sideID":side,"started":False,"ended":False,
            "byBookmaker":{"draftkings":{"available":True,"odds":"-110","overUnder":"9.5","lastUpdatedAt":"2027-01-02T19:59:00Z"}}}
    return {"success":True,"data":[{"leagueID":"NBA","type":"match","players":{"P":{"playerID":"P"}},"status":{"started":False,"ended":False,"startsAt":"2027-01-02T21:00:00Z"},"odds":o}]}
class Smoke(unittest.TestCase):
    def test_disabled_and_missing(self):
        def forbidden(*a):self.fail("unexpected provider call")
        self.assertEqual(run("test",False,forbidden)["requests_attempted"],0)
        self.assertEqual(run("",True,forbidden)["status"],"MISSING_GITHUB_SECRET")
    def test_quota_guard(self):
        def fake(path,key,params=None):
            self.assertEqual(path,"/account/usage");return quota(2400)
        r=run("test",True,fake)
        self.assertEqual(r["status"],"AUTH_OK_QUOTA_GUARD")
        self.assertEqual(r["odds_event_requests_attempted"],0)
        self.assertNotIn("DO_NOT_PRINT",str(r))
    def test_one_request_and_safe_report(self):
        calls=[]
        def fake(path,key,params=None):
            calls.append(path)
            if path=="/account/usage":return quota()
            self.assertEqual(params["limit"],"1");self.assertEqual(params["bookmakerID"],"draftkings")
            self.assertEqual(params["started"],"false");self.assertNotIn(key,str(params))
            return event()
        r=run("test-key",True,fake,lambda:T)
        self.assertEqual(calls,["/account/usage","/events"])
        self.assertEqual(r["status"],"AUTH_OK_ODDS_SCHEMA_CHECKED")
        self.assertTrue(r["book_two_sided_fresh_half_line"])
        for x in ("test-key","DO_NOT_PRINT","9.5","points-P-game-ou"):self.assertNotIn(x,str(r))
    def test_schema_and_stale(self):
        b=event();b["data"][0]["odds"]["points-P-game-ou-under"]["byBookmaker"]["draftkings"]["lastUpdatedAt"]="2027-01-02T19:30:00Z"
        self.assertFalse(inspect_event(b,T,T)["book_two_sided_fresh_half_line"])
        b["data"].append(copy.deepcopy(b["data"][0]))
        with self.assertRaises(SafeFailure):inspect_event(b,T,T)
    def test_new_style_usage_and_alternate_tier(self):
        d=quota();rename={"max-requests":"maxRequestsPerInterval","max-entities":"maxEntitiesPerInterval","current-requests":"currentIntervalRequests","current-entities":"currentIntervalEntities"}
        d["data"]["rateLimits"]={name:{rename[k]:v for k,v in z.items()} for name,z in d["data"]["rateLimits"].items()}
        self.assertTrue(permits_one(limits(d)))
        d["data"]["tier"]="pro"
        with self.assertRaises(SafeFailure):limits(d)
if __name__=="__main__":unittest.main()
