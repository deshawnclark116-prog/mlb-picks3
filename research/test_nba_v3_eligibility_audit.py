"""Research-only: the eligibility ledger must not change the role forecast."""
import unittest
from nba.nba_v3_phase1_engine import role_pool

def history(pid, indices):
    return [{"team_game_index":i,"player":pid,"minutes":24,"started":False,
        "points":10,"rebounds":4,"assists":3,"three_pointers_made":1} for i in indices]

class EligibilityAuditTest(unittest.TestCase):
    def test_exact_filter_reasons_and_no_numeric_change(self):
        spec={
            ("1","101"):[15,16,17,18,19],
            ("1","102"):[16,17,18,19],
            ("2","103"):[15,16,17,18,19],("3","103"):[15,16,17,18,19],
            ("2","104"):[15,16,17,18,19],
            ("1","105"):[2,3,4,5,6],
            ("1","106"):[15,16,17],("2","106"):[15,16,17]}
        histories={k:history(k[1],v) for k,v in spec.items()}
        first={k:v[0] for k,v in spec.items()};last={k:v[-1] for k,v in spec.items()}
        args=("1",histories,{"1":20,"2":20,"3":20},first,last,[str(n) for n in range(101,107)])
        kw={"asof_utc":"2026-12-23T23:00:00Z","tipoff_utc":"2026-12-24T03:00:00Z"}
        a=role_pool(*args,**kw);ledger={};b=role_pool(*args,**kw,eligibility_audit=ledger)
        self.assertEqual(a,b)
        self.assertEqual({k:v["reason"] for k,v in ledger.items()},
            {"101":"ELIGIBLE_ROLE_POOL","102":"NO_SINGLE_TEAM_WITH_MINIMUM_HISTORY",
             "103":"MULTIPLE_ELIGIBLE_FORMER_TEAMS","104":"ELIGIBLE_ROLE_POOL",
             "105":"MORE_THAN_7_GAMES_ABSENT_NO_CONFIRMED_ACTIVE","106":"NO_SINGLE_TEAM_WITH_MINIMUM_HISTORY"})
        self.assertEqual(ledger["105"]["games_since_last_appearance"],13)
        self.assertEqual(ledger["104"]["chosen_history_team"],"2")
        self.assertEqual(ledger["106"]["total_prior_boxes"],6)

if __name__=="__main__":unittest.main()
