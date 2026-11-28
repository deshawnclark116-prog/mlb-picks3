import unittest
from nba_world.multi_grade import fixed_compare
class MultiGradeTests(unittest.TestCase):
    def test_fixed_target_not_challenger_target(self):
        a={"game":"g","pid":"p","market":"points","y":4,"played":True,
           "projection":5.,"target":5,"p":.6,"p_active":1.,"hit":0,"rank":1,"injury_rank":None,"survival":[.9,.8,.7,.65,.6]}
        b={**a,"target":3,"p":.8,"hit":1,"projection":3.,"survival":[.99,.9,.8,.6,.4]}
        r=fixed_compare([a],[b])
        self.assertAlmostEqual(r["markets"]["points"]["new_brier"],.16)
        self.assertEqual(r["top"][4]["new_p"]["hits"],0)
