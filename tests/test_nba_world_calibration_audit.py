import unittest
from nba_world.calibration_audit import audit,top
class CalibrationAuditTests(unittest.TestCase):
    def test_fixed_buckets_include_misses_and_boundary(self):
        r=[{"game":"g","player":str(i),"market":"points","p":p,"hit":h} for i,(p,h) in enumerate([(.6,0),(.65,1),(.8,0),(1.,1)])]
        z=audit(r,"p","hit")
        self.assertEqual(z["overall"]["n"],4)
        self.assertEqual(z["thresholds"]["0.8"]["n"],2)
        self.assertEqual(sum(b["n"] for b in z["bins"]),4)
        self.assertEqual(top(r,"p","hit")["1"]["all"]["hits"],1)
    def test_empty_bin(self):
        self.assertIsNone(audit([],"p","hit")["overall"]["rate"])
