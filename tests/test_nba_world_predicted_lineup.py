import unittest
from nba_world.predicted_lineup import choose_five
class StarterTests(unittest.TestCase):
    def test_exact_five(self):
        p={str(i):i/10 for i in range(10)}
        self.assertEqual(choose_five(list(p),p),set("56789"))
    def test_insufficient_roster(self):
        self.assertEqual(choose_five(["a"],{"a":.9}),set())
