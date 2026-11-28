import unittest
from nba_world.routed_replay import PROB_HEAD,MEAN_HEAD,START,END,TRAIN_END,CAL_END
class RoutedTests(unittest.TestCase):
    def test_frozen_map(self):
        self.assertEqual(PROB_HEAD,("box","box","box","direct"))
        self.assertEqual(MEAN_HEAD,("direct","direct","direct","box"))
        self.assertTrue(TRAIN_END<CAL_END<START<END)
