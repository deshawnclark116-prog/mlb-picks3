import unittest,numpy as np
from scripts.soccer_joint_shot_research import forecast,tau
class TestJoint(unittest.TestCase):
    def test_distribution(self):
        x=np.zeros((2,3));f=(np.zeros(3),np.ones(3),np.array([.3,0,0,0,-.03]))
        p=forecast(x,f);self.assertAlmostEqual(p.sum(),1);self.assertAlmostEqual(p[0],p[2])
    def test_tau(self):
        self.assertAlmostEqual(float(tau(1,1,np.array(0),np.array(0),-.03)),1.03)
