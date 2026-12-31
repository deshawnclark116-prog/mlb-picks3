import unittest
from scripts.soccer_dixon_coles_research import distribution,tau,fit
class CorrelationTests(unittest.TestCase):
    def test_negative_rho_increases_draw_mass_and_preserves_total(self):
        a=distribution(1.4,1.2,0);b=distribution(1.4,1.2,-.12)
        self.assertAlmostEqual(sum(b),1.)
        self.assertGreater(b[1],a[1])
    def test_positive_and_extreme_rates_nonnegative(self):
        for rho in (-.2,.2):
            p=distribution(5.,5.,rho)
            self.assertTrue(all(x>=0 for x in p))
            self.assertAlmostEqual(sum(p),1.)
    def test_draw_likelihood_fits_negative_rho(self):
        rows=[{"h":1.4,"a":1.2,"gh":0,"ga":0} for _ in range(100)]
        self.assertLess(fit(rows),0)
if __name__=="__main__":unittest.main()
