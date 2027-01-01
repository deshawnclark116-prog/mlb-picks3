import unittest
from scripts.soccer_moneyline_settlement_shadow import validate,sha,canon,parse_results,grade
def fixture():
 f={"league":"ENG_1_premier-league","season":"2026-27","date":"2026-12-18","home":"A","away":"B","source":"open-matchday/fixture/ENG_1_premier-league","moneylineModelVersion":"SOCCER_ML_ENSEMBLE_V2","moneylineCapturedAt":"2026-12-16T00:00:00Z","probabilities":{"home":.4,"draw":.25,"away":.35},"originalMoneyline":{"home":.35,"draw":.25,"away":.4}}
 key=sha(canon([f[x] for x in ("league","season","date","home","away")]))[:32]
 return {"id":key,"captured_at_utc":f["moneylineCapturedAt"],"model_version":f["moneylineModelVersion"],"source_results_sha256":"a"*64,"source_fixtures_sha256":"b"*64,"forecast":f}
class T(unittest.TestCase):
 def test_original_id_and_pregame_proof(self):
  r=fixture();self.assertEqual(validate(r,r["id"],"2026-12-16T01:00:00Z"),r["forecast"])
  with self.assertRaisesRegex(ValueError,"PREGAME"):validate(r,r["id"],"2026-12-18T00:00:00Z")
  with self.assertRaisesRegex(ValueError,"ID_MISMATCH"):validate(r,"wrong","2026-12-16T01:00:00Z")
 def test_missing_and_duplicate_are_not_loss(self):
  raw=b"date,home,away,ft_home,ft_away,source\n2026-12-18,A,B,1,0,x\n2026-12-18,A,B,1,0,x\n2026-12-18,C,D,,1,x\n2026-12-18,E,F,0,0,x\n"
  r,i=parse_results("ENG_1_premier-league",raw)
  self.assertEqual(len(r),1);self.assertEqual(len(i),2)
 def test_draw_not_team_win(self):
  p=fixture()["forecast"]["probabilities"];self.assertFalse(grade(p,1,1)["hit"]);self.assertTrue(grade(p,2,1)["hit"])
if __name__=="__main__":unittest.main(verbosity=2)
