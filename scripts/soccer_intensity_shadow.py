"""Strict, authorization-gated shadow scorer for the frozen joint DC challenger.
Inputs supplied through an authorized feed adapter; no network, no serving writes.
A real receipt cannot be backdated. Tests use a separate non-promotable mode.
"""
import argparse,collections,datetime as dt,hashlib,json,math,os
from pathlib import Path
import numpy as np
from scripts.soccer_joint_shot_research import design,fit,forecast,asof
from scripts.soccer_rolling_intensity_research import week

UTC=dt.timezone.utc
def ts(v):
    t=dt.datetime.fromisoformat(v.replace('Z','+00:00'))
    if t.tzinfo is None:raise ValueError('timezone required')
    return t.astimezone(UTC)
def sha(raw):return hashlib.sha256(raw).hexdigest()
def canon(x):return json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def probability(p):
    p=np.asarray(p,float)
    if p.shape!=(3,) or not np.isfinite(p).all() or min(p)<0 or abs(p.sum()-1)>1e-6:raise ValueError('invalid probabilities')
    return p
def rights(approval,provider,now):
    if approval.get('provider')!=provider or approval.get('scope')!='soccer_prospective_shadow' or not approval.get('permission_reference'):
        raise ValueError('authorized source approval required')
    if not ts(approval['valid_from_utc'])<=now<=ts(approval['valid_until_utc']):
        raise ValueError('approval not effective')
def build(snapshot,approval,now,*,test=False):
    rights(approval,snapshot['provider'],now)
    observed=ts(snapshot['observed_at_utc']);f=snapshot['fixture'];kick=ts(f['kickoff_utc']);inc=f['incumbent']
    if not observed<=now<kick or (now-observed).total_seconds()>300:raise ValueError('snapshot stale or kickoff passed')
    if ts(inc['created_at_utc'])!=observed:raise ValueError('incumbent not on exact snapshot time')
    if not inc.get('model_sha256') or inc.get('snapshot_key')!=snapshot['snapshot_key']:raise ValueError('incumbent snapshot mismatch')
    p0=probability(inc['p_hda'])
    if f['home_id']==f['away_id']:raise ValueError('invalid fixture identity')
    # History uses only final provider records available at observation time.
    # All current-fixture fields are separate, never included in training.
    hist=collections.defaultdict(lambda:collections.defaultdict(list));seen=set();train=[]
    cutoff=asof(week(observed.date().isoformat()))
    rows=sorted(snapshot['history'],key=lambda r:(r['game_date'],r['event_id']))
    for r in rows:
        if r['event_id'] in seen or r['event_id']==f['event_id']:raise ValueError('duplicate or target outcome in history')
        seen.add(r['event_id'])
        if not ts(r['result_observed_at_utc'])<=observed or ts(r['kickoff_utc'])>=observed or r.get('status')!='FINAL':
            raise ValueError('noncausal or unverified history')
        d=r['game_date'];h,a=r['home_id'],r['away_id'];league=r['league_id'];y=r['goals'];s=r['shots'];t=r['sot'];red=r['red_cards']
        if not isinstance(y,list) or len(y)!=2 or any(type(v)!=int or v<0 for v in y):raise ValueError('invalid final')
        for v in (s,t,red):
            if len(v)!=2 or any(x is not None and (not isinstance(x,(float,int)) or not math.isfinite(x) or x<0) for x in v):raise ValueError('invalid stats')
        hh=hist[league];x=design(hh,h,a,d)
        if x is not None and d<=cutoff:train.append((x,y))
        valid=red==[0,0] and None not in s+t
        for i,team in enumerate((h,a)):
            j=1-i;hh[team].append((d,y[i],y[j],0,0,t[i],t[j],s[i],s[j],valid))
    x=design(hist[f['league_id']],f['home_id'],f['away_id'],observed.date().isoformat())
    if x is None or len(train)<100:raise ValueError('insufficient causal approved shot history')
    model=fit(np.array([r[0] for r in train]),np.array([r[1] for r in train]),True)
    p=probability(forecast(x,model))
    code=sha(Path(__file__).read_bytes());algorithm=sha(Path(__file__).with_name('soccer_joint_shot_research.py').read_bytes())
    return dict(schema='soccer_intensity_shadow_v1',tier='synthetic_test' if test else 'prospective_strict_candidate',
        event_id=f['event_id'],market='three_way_moneyline',kickoff_utc=kick.isoformat(),created_at_utc=now.isoformat(),
        snapshot_observed_at_utc=observed.isoformat(),snapshot_sha256=sha(canon(snapshot)),approval_sha256=sha(canon(approval)),
        same_snapshot_incumbent_sha256=inc['model_sha256'],challenger_code_sha256=code,algorithm_sha256=algorithm,
        training_cutoff=cutoff,training_n=len(train),incumbent_hda=p0.tolist(),challenger_hda=p.tolist(),promotion_eligible=False)
def write_once(root,receipt):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    key=sha(canon([receipt['event_id'],receipt['market']]))
    target=root/(key+'.json')
    with target.open('xb') as f:f.write(canon(receipt))
    return target
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--snapshot',required=True);p.add_argument('--approval',required=True);p.add_argument('--out-dir',required=True);a=p.parse_args()
    snap=json.loads(Path(a.snapshot).read_text());approval=json.loads(Path(a.approval).read_text())
    r=build(snap,approval,dt.datetime.now(UTC));print(write_once(a.out_dir,r))
