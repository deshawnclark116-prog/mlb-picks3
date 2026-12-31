import unittest
import numpy as np
from nba.nba_three_hybrid_diagnostics import mixture_pmf,tilt_mean,binned_murphy,played_metrics
class HybridTests(unittest.TestCase):
    def test_exact_mixture(self):
        p=mixture_pmf([0,2],2,2)
        np.testing.assert_allclose(p,[.65,.2,.15])
    def test_mean_tilt(self):
        p=mixture_pmf([1,3,5],2,5)
        q=tilt_mean(p,2.7)
        self.assertAlmostEqual(q@np.arange(len(q)),2.7)
        self.assertAlmostEqual(q.sum(),1)
        self.assertIsNone(tilt_mean(p,6))
        self.assertEqual(tilt_mean(p,0)[0],1)
    def test_decomposition(self):
        r=binned_murphy([.12,.18,.82,.91],[0,1,1,0])
        self.assertAlmostEqual(r["brier"],r["REL"]-r["RES"]+r["UNC"]+r["within_bin_residual"])
    def test_median(self):
        r=played_metrics([.6,.8,1.],.6,0)
        self.assertEqual(r["median_abs_error"],0)
        self.assertAlmostEqual(r["mean_abs_error"],.6)
