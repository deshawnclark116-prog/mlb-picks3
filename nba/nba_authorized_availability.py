"""Permission-gated NBA official report intake, no network and no serving writes.
An authorized adapter may supply the original PDF bytes and explicit parsed status
rows. Missing players and not-yet-submitted teams are never called available.
"""
import argparse,datetime as dt,hashlib,json,math,re
from pathlib import Path
from zoneinfo import ZoneInfo
from pypdf import PdfReader
UTC=dt.timezone.utc;ET=ZoneInfo('America/New_York')
STATES={'AVAILABLE','PROBABLE','QUESTIONABLE','DOUBTFUL','OUT','INACTIVE'}
def t(value):
    x=dt.datetime.fromisoformat(value.replace('Z','+00:00'))
    if x.tzinfo is None:raise ValueError('timezone required')
    return x.astimezone(UTC)
def digest(raw):return hashlib.sha256(raw).hexdigest()
def canon(obj):return json.dumps(obj,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def report_time(pdf):
    text=PdfReader(pdf).pages[0].extract_text()
    m=re.search(r'Injury Report\s*:\s*(\d{1,2}/\d{1,2}/(?:\d{4}|\d{2}))\s+(\d{1,2}:\d{2}\s*[AP]M)',text,re.I)
    if not m:raise ValueError('official report timestamp not recognized')
    d=m[1];yr='%Y' if len(d.split('/')[-1])==4 else '%y'
    stamp=dt.datetime.strptime(d+' '+re.sub(r'\s+','',m[2]).upper(),'%m/%d/'+yr+' %I:%M%p').replace(tzinfo=ET)
    if stamp.minute%15:raise ValueError('not a 15-minute report slot')
    return stamp.astimezone(UTC)
def capture(pdf_path,parsed,approval,now):
    pdf=Path(pdf_path);raw=pdf.read_bytes();h=digest(raw)
    if not raw.startswith(b'%PDF-') or not 0<len(raw)<20_000_000:raise ValueError('invalid PDF')
    if approval.get('provider')!='NBA' or approval.get('scope')!='nba_availability_shadow' or not approval.get('permission_reference') or not t(approval['valid_from_utc'])<=now<=t(approval['valid_until_utc']):
        raise ValueError('authorized provider permission required')
    pub=report_time(pdf)
    if not pub<=now or (now-pub).total_seconds()>45*60:raise ValueError('future or stale report')
    if parsed.get('source_pdf_sha256')!=h:raise ValueError('parsed status source mismatch')
    if t(parsed['report_published_at_utc'])!=pub:raise ValueError('report time mismatch')
    seen=set();out=[];skipped=[]
    for r in parsed['rows']:
        key=(r['event_id'],r['team_id'],r['player_id'])
        if key in seen:raise ValueError('ambiguous player event')
        seen.add(key)
        if t(r['kickoff_utc'])<=now:skipped.append(key);continue
        st=r['status'].upper()
        if st not in STATES or r.get('team_submission')!='SUBMITTED' or not r.get('exact_identity_proof') or not r.get('source_page'):
            skipped.append(key);continue
        # Report entries must be independently matched to the canonical roster
        # and fixture; parsed source page is retained for audit.
        out.append(dict(event_id=key[0],team_id=key[1],player_id=key[2],kickoff_utc=r['kickoff_utc'],status=st,source_page=r['source_page'],exact_identity_proof=r['exact_identity_proof']))
    if len(out)+len(skipped)!=len(parsed['rows']):raise ValueError('row conservation')
    return dict(schema='nba_availability_report_shadow_v1',provider='NBA',report_published_at_utc=pub.isoformat(),observed_at_utc=now.isoformat(),
        source_pdf_sha256=h,parsed_sha256=digest(canon(parsed)),approval_sha256=digest(canon(approval)),certified_status_rows=out,excluded_count=len(skipped),
        absent_player_policy='UNKNOWN_NOT_ACTIVE_CERTIFIED',not_yet_submitted_policy='UNKNOWN_NOT_ACTIVE_CERTIFIED',promotion_eligible=False)
def append(root,pdf,receipt):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    key=receipt['source_pdf_sha256'];target=root/(key+'.json');blob=root/(key+'.pdf')
    with blob.open('xb') as f:f.write(Path(pdf).read_bytes())
    with target.open('xb') as f:f.write(canon(receipt))
    return target
def return_restriction_proxy(history,cutoff,min_absence=3):
    # No injury diagnosis or actual cap inference. Explicit pre-capture player-game
    # outcomes only, and missing participation breaks streak certainty.
    rows=sorted((r for r in history if t(r['observed_at_utc'])<=cutoff and t(r['game_end_utc'])<cutoff),key=lambda r:t(r['game_end_utc']))
    if any(r['status'] not in ('PLAYED','DNP_CONFIRMED') for r in rows):return {'state':'UNKNOWN','games_since_return':None}
    if not rows:return {'state':'UNKNOWN','games_since_return':None}
    absent=played=0;last_return=None
    for r in rows:
        if r['status']=='DNP_CONFIRMED':absent+=1;played=0
        else:
            if absent>=min_absence:last_return=1
            elif last_return is not None and absent==0:last_return+=1
            else:last_return=None
            absent=0;played+=1
    if absent>=min_absence:return {'state':'RETURN_PENDING','games_since_return':0}
    if last_return is not None:return {'state':'RECENT_RETURN_PROXY' if last_return<=3 else 'RETURN_HISTORY','games_since_return':last_return}
    return {'state':'NO_CERTIFIED_RETURN_STREAK','games_since_return':None}
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--pdf',required=True);p.add_argument('--parsed',required=True);p.add_argument('--approval',required=True);p.add_argument('--out-dir',required=True);a=p.parse_args()
    r=capture(a.pdf,json.loads(Path(a.parsed).read_text()),json.loads(Path(a.approval).read_text()),dt.datetime.now(UTC))
    print(append(a.out_dir,a.pdf,r))
