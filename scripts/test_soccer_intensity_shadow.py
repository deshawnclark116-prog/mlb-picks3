import datetime as dt,tempfile,unittest
from pathlib import Path
from scripts.soccer_intensity_shadow import build,write_once,UTC
class ShadowTest(unittest.TestCase):
    def inputs(self):
        now=dt.datetime(2026,12,31,19,tzinfo=UTC)
        history=[]
        for i in range(180):
            day=now-dt.timedelta(days=190-i)
            h,a=('a','b') if i%2==0 else ('b','a')
            history.append(dict(event_id=str(i),league_id='l',game_date=day.date().isoformat(),kickoff_utc=day.isoformat(),result_observed_at_utc=(day+dt.timedelta(hours=2)).isoformat(),status='FINAL',home_id=h,away_id=a,goals=[i%3,(i+1)%3],shots=[12,10],sot=[5,4],red_cards=[0,0]))
        snap=dict(provider='synthetic',observed_at_utc=now.isoformat(),snapshot_key='sample',history=history,fixture=dict(event_id='future',league_id='l',home_id='a',away_id='b',kickoff_utc=(now+dt.timedelta(hours=2)).isoformat(),incumbent=dict(model_sha256='a'*64,snapshot_key='sample',created_at_utc=now.isoformat(),p_hda=[.45,.3,.25])))
        ap=dict(provider='synthetic',scope='soccer_prospective_shadow',permission_reference='test only',valid_from_utc=(now-dt.timedelta(days=1)).isoformat(),valid_until_utc=(now+dt.timedelta(days=1)).isoformat())
        return snap,ap,now
    def test_receipt(self):
        s,a,n=self.inputs();r=build(s,a,n,test=True)
        self.assertAlmostEqual(sum(r['challenger_hda']),1);self.assertEqual(r['tier'],'synthetic_test')
        with tempfile.TemporaryDirectory() as p:
            write_once(p,r)
            with self.assertRaises(FileExistsError):write_once(p,r)
    def test_reject(self):
        s,a,n=self.inputs()
        with self.assertRaises(ValueError):build(s,{},n,test=True)
        with self.assertRaises(ValueError):build(s,a,n+dt.timedelta(hours=3),test=True)
        s['history'][0]['result_observed_at_utc']=(n+dt.timedelta(days=1)).isoformat()
        with self.assertRaises(ValueError):build(s,a,n,test=True)
if __name__=='__main__':unittest.main()
