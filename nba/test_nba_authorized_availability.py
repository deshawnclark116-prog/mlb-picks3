import datetime as dt,tempfile,unittest
from pathlib import Path
from reportlab.pdfgen import canvas
from nba.nba_authorized_availability import capture,append,digest,UTC,return_restriction_proxy
class AvailabilityTest(unittest.TestCase):
    def test_capture(self):
        now=dt.datetime(2027,1,1,1,17,tzinfo=UTC)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'input.pdf';c=canvas.Canvas(str(p));c.drawString(20,750,'Injury Report: 12/31/26 08:15 PM');c.save()
            def row(pid,status,submission='SUBMITTED'):
                return dict(event_id='g',team_id='t',player_id=pid,status=status,team_submission=submission,kickoff_utc=(now+dt.timedelta(hours=1)).isoformat(),exact_identity_proof='synthetic roster key',source_page=1)
            parsed=dict(source_pdf_sha256=digest(p.read_bytes()),report_published_at_utc=(now-dt.timedelta(minutes=2)).isoformat(),rows=[row('p','AVAILABLE'),row('q','UNKNOWN','NOT_YET_SUBMITTED')])
            ap=dict(provider='NBA',scope='nba_availability_shadow',permission_reference='synthetic test',valid_from_utc=(now-dt.timedelta(days=1)).isoformat(),valid_until_utc=(now+dt.timedelta(days=1)).isoformat())
            r=capture(p,parsed,ap,now);self.assertEqual(len(r['certified_status_rows']),1);self.assertEqual(r['excluded_count'],1)
            append(Path(d)/'archive',p,r)
            with self.assertRaises(FileExistsError):append(Path(d)/'archive',p,r)
            with self.assertRaises(ValueError):capture(p,parsed,{},now)
            with self.assertRaises(ValueError):capture(p,parsed,ap,now+dt.timedelta(hours=1))
    def test_return(self):
        n=dt.datetime(2027,1,1,tzinfo=UTC)
        h=[dict(status=s,game_end_utc=(n-dt.timedelta(days=10-i)).isoformat(),observed_at_utc=(n-dt.timedelta(days=9-i)).isoformat()) for i,s in enumerate(['PLAYED','DNP_CONFIRMED','DNP_CONFIRMED','DNP_CONFIRMED','PLAYED'])]
        self.assertEqual(return_restriction_proxy(h,n)['games_since_return'],1)
        h[2]['status']='UNKNOWN';self.assertEqual(return_restriction_proxy(h,n)['state'],'UNKNOWN')
if __name__=='__main__':unittest.main()
