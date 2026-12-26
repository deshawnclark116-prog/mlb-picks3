import unittest
import urllib.error
from unittest.mock import patch,MagicMock
from nba.nba_settlement_shadow import parse_final,state_actual,fetch_bytes
def fixture():
    g={"game_id":"42","home_id":"1","away_id":"2","tipoff_utc":"2026-12-25T19:00:00Z"}
    comp={"id":"42","date":g["tipoff_utc"],"status":{"type":{"name":"STATUS_FINAL","completed":True,"state":"post"}},"competitors":[{"homeAway":"home","team":{"id":"1"},"score":"8"},{"homeAway":"away","team":{"id":"2"},"score":"5"}]}
    def club(tid,score):
        return {"team":{"id":tid},"statistics":[{"labels":["MIN","PTS","REB","AST","3PT","FG","TO"],"athletes":[{"athlete":{"id":"11"+tid},"didNotPlay":False,"stats":["12:45",str(score),"2","1","1-2","--","--"]},{"athlete":{"id":"22"+tid},"didNotPlay":True,"stats":[]},{"athlete":{"id":"33"+tid},"stats":[]}]}]}
    return g,{"header":{"id":"42","competitions":[comp]},"boxscore":{"players":[club("1",8),club("2",5)]}}
class T(unittest.TestCase):
    def test_optional_placeholder_does_not_destroy_game(self):
        g,p=fixture();x=parse_final(p,g)
        self.assertEqual(state_actual(x,"1","111","points"),("SINGLE_SOURCE_PROVISIONAL",8))
        self.assertEqual(x["missing_fields"],{"FG":2,"TO":2})
    def test_absence_dnp_unknown_are_distinct(self):
        g,p=fixture();x=parse_final(p,g)
        self.assertEqual(state_actual(x,"1","221","points"),("EXPLICIT_DNP",None))
        self.assertEqual(state_actual(x,"1","331","points"),("PARTICIPATION_UNVERIFIED",None))
        self.assertEqual(state_actual(x,"1","999","points"),("PARTICIPATION_UNVERIFIED",None))
    def test_missing_core_row_isolated(self):
        g,p=fixture();p["boxscore"]["players"][0]["statistics"][0]["athletes"][0]["stats"][2]="--"
        x=parse_final(p,g);self.assertEqual(state_actual(x,"1","111","rebounds"),("PLAYER_STAT_FIELD_ABSENT",None))
        self.assertEqual(state_actual(x,"1","111","assists"),("SINGLE_SOURCE_PROVISIONAL",1))
    def test_bad_total_wrong_identity_fail_closed(self):
        g,p=fixture();p["header"]["competitions"][0]["competitors"][0]["score"]="9"
        with self.assertRaisesRegex(ValueError,"POINT_TOTAL"):parse_final(p,g)
        g,p=fixture();p["header"]["id"]="999"
        with self.assertRaisesRegex(ValueError,"EVENT_ID"):parse_final(p,g)
    def test_retry_transient_and_not_contract_error(self):
        response=MagicMock();response.__enter__.return_value.read.return_value=b"ok"
        with patch("urllib.request.urlopen",side_effect=[OSError("TLS"),response]) as opener,patch("time.sleep"):
            self.assertEqual(fetch_bytes("https://example.invalid"),(b"ok",2));self.assertEqual(opener.call_count,2)
        err=urllib.error.HTTPError("https://example.invalid",400,"contract",None,None)
        with patch("urllib.request.urlopen",side_effect=err) as opener,patch("time.sleep"):
            with self.assertRaises(urllib.error.HTTPError):fetch_bytes("https://example.invalid")
            self.assertEqual(opener.call_count,1)
    def test_future_not_final(self):
        g,p=fixture();p["header"]["competitions"][0]["status"]["type"]={"name":"STATUS_SCHEDULED","completed":False,"state":"pre"}
        self.assertEqual(parse_final(p,g)["status"],"PENDING_START")
if __name__=="__main__":unittest.main(verbosity=2)
