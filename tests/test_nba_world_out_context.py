import unittest
from nba_world.out_context import roster_states
class OutContextTests(unittest.TestCase):
    def test_out_only_and_conflicts_fail_closed(self):
        rows=[{"team_id":"1","player_id":p,"reported_status":s}
              for p,s in (("a","OUT"),("a","QUESTIONABLE"),("b","OUT"),("c","DOUBTFUL"),("d","UNKNOWN"))]
        full,adj,removed=roster_states({"rows":rows},("1","2"))
        self.assertEqual(set(full["1"]),{"a","b","c","d"})
        self.assertEqual(removed["1"],{"b"})
        self.assertEqual(set(adj["1"]),{"a","c","d"})
