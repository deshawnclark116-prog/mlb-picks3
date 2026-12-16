import json,csv,io,math,hashlib
from pathlib import Path
from urllib.request import urlopen,Request
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict,Counter
from datetime import date,timedelta,datetime
from zoneinfo import ZoneInfo
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
ROOT=Path('frozen_audit/docs/soccer_wide')
LIVE=Path('docs/soccer_moneyline_v2')
LIVE.mkdir(exist_ok=True,parents=True)
current=json.loads(Path('/tmp/soccer-current.json').read_text())
now=current['generated_at_utc'];today=now[:10]
assert current['asof_calendar_day_utc']==today
board=json.loads((ROOT/'board.json').read_text())
grades={p.stem:json.loads(p.read_text()) for p in (ROOT/'grades').glob('*.json')}
orig={p.stem:json.loads(p.read_text()) for p in (ROOT/'originals').glob('*.json') if p.stem in grades}
assert len(grades)==len(orig)==1982
def outcome(h,a):return 0 if h>a else 2 if h<a else 1
def key(r):return (r['league'],r['date'],r['home'],r['away'])
queries=defaultdict(list);official={};checks=Counter()
for k,o in orig.items():
    g=grades[k];f=o['forecast'];d=o['captured_at_utc'][:10]
    assert d<f['date']==g['date'] and o['captured_at_utc']==g['original_captured_at_utc']
    assert f['league']==g['league'] and k==g['id']==o['id']
    p=np.array([f['probabilities'][s] for s in ('home','draw','away')])
    y=outcome(g['final_home_goals'],g['final_away_goals'])
    assert abs(np.sum((p-np.eye(3)[y])**2)-g['model_three_way_brier'])<1e-5
    official[k]={'f':f,'d':d,'p':p,'y':y,'score':(g['final_home_goals'],g['final_away_goals'])}
    queries[f['league']].append((d,k,f))
cutoff=min(v['d'] for v in official.values())
print('FIXED_EVALUATION_CUTOFF',cutoff,flush=True)
sources={r['competition']:r['resultsUrl'] for r in board['source_receipts']}
def fetch(l):
    try:
        u=sources[l]
        assert u.startswith('https://raw.githubusercontent.com/oladeeayo/open-matchday/master/data/')
        with urlopen(Request(u,headers={'User-Agent':'soccer-research'}),timeout=35) as f:raw=f.read(1500001)
        assert len(raw)<1500001
        rs=[];seen=set()
        for r in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
            assert r['source'] and r['home']!=r['away']
            h,a=int(r['ft_home']),int(r['ft_away']);assert 0<=h<=35 and 0<=a<=35
            d=date.fromisoformat(r['date']).isoformat();k=(l,d,r['home'],r['away'])
            assert k not in seen;seen.add(k)
            rs.append({'league':l,'date':d,'home':r['home'],'away':r['away'],'h':h,'a':a})
        return l,rs,hashlib.sha256(raw).hexdigest(),None
    except Exception as e:return l,[],None,str(e)[:120]
live_sources={r['competition']:r for r in current['source_receipts']}
training_leagues=set(queries)
sources.update({l:v['resultsUrl'] for l,v in live_sources.items()})
with ThreadPoolExecutor(max_workers=8) as pool:data=list(pool.map(fetch,sorted(training_leagues|set(live_sources))))
raw={l:r for l,r,sha,e in data if not e and l in training_leagues}
all_raw={l:r for l,r,sha,e in data if not e and l in live_sources and sha==live_sources[l]['resultsSha256']}
source_hash={l:sha for l,r,sha,e in data if not e}
print('SOURCE_AUDIT',json.dumps({'leagues':len(raw),'games':sum(map(len,raw.values())),'errors':{l:e for l,r,s,e in data if e}}),flush=True)
# Independent causal team state. Direct multiclass labels, not score
# probabilities, no incumbent forecasts as features. Opponent strength
# updates both attack and defense using surprise in actual goals.
def design(rs,qs):
    state=defaultdict(lambda:{'n':0,'rating':0.,'atk':0.,'def':0.,'form':np.zeros(3),'long':np.zeros(3),'var':0.,'last':None})
    league=np.array([14*1.46,14*1.16,14.,14.])
    dates=defaultdict(list);requests=defaultdict(list)
    for r in rs:
        dates[r['date']].append(r)
        asof=(date.fromisoformat(r['date'])-timedelta(days=1)).isoformat()
        if r['date']<cutoff:requests[asof].append(('train',r,r))
    for d,k,f in qs:requests[d].append(('test',k,f))
    out=[]
    def features(r,d):
        H,A=state[r['home']],state[r['away']]
        mh,ma=league[:2]/league[2:]
        x=[]
        for z in (H,A):
            rest=min(40,(date.fromisoformat(d)-date.fromisoformat(z['last'])).days) if z['last'] else 40
            x.extend([z['rating'],z['atk'],z['def'],*z['form'],*z['long'],z['var'],math.log1p(z['n']),rest])
        return np.r_[x,H['rating']-A['rating'],H['atk']-A['def'],A['atk']-H['def'],mh,ma]
    for d in sorted(set(dates)|set(requests)):
        for typ,k,r in requests[d]:
            H,A=state[r['home']],state[r['away']]
            if typ=='train' and (H['n']<4 or A['n']<4 or league[2]<59):continue
            out.append((typ,k,features(r,d)))
        pending=[]
        mh,ma=league[:2]/league[2:]
        for r in dates[d]:
            H,A=state[r['home']],state[r['away']]
            h,a=r['h'],r['a'];gd=h-a
            # Elo result expectation with venue, learning from score
            # margin only in step magnitude; attack/defense separately.
            pr=1/(1+math.exp(-np.clip(H['rating']-A['rating']+.25,-10,10)))
            result=1. if gd>0 else .5 if gd==0 else 0.
            change=.18*(result-pr)*(1+.3*min(3,abs(gd)))
            he=math.exp(np.clip(math.log(mh)+H['atk']-A['def'],-2,2))
            ae=math.exp(np.clip(math.log(ma)+A['atk']-H['def'],-2,2))
            hr=np.clip((h-he)/max(.7,he),-2,3);ar=np.clip((a-ae)/max(.7,ae),-2,3)
            for t,own,opp,delta,off,allowed in [(r['home'],h,a,change,hr,ar),(r['away'],a,h,-change,ar,hr)]:
                pending.append((t,np.array([own,opp,1. if own>opp else .5 if own==opp else 0.]),delta,off,allowed))
            league+=np.array([h,a,1,1])
        for t,obs,delta,off,allowed in pending:
            s=state[t];s['n']+=1;s['rating']+=delta
            s['atk']=np.clip(.997*s['atk']+.075*off,-1.5,1.5)
            s['def']=np.clip(.997*s['def']-.075*allowed,-1.5,1.5)
            s['var']=.85*s['var']+.15*(obs[0]-obs[1])**2
            s['form']=.72*s['form']+.28*obs;s['long']=.92*s['long']+.08*obs;s['last']=d
    return out
train=[];labels=[];test=[];ids=[]
for l,rs in raw.items():
    lookup={key(r):(r['h'],r['a']) for r in rs}
    valid=[]
    for d,k,f in queries[l]:
        if lookup.get(key(f))!=official[k]['score']:
            checks['source_final_mismatch_or_missing']+=1;continue
        valid.append((d,k,f))
    for typ,k,x in design(rs,valid):
        if typ=='train':train.append(x);labels.append(outcome(k['h'],k['a']))
        else:ids.append(k);test.append(x)
X=np.array(train);y=np.array(labels);T=np.array(test);actual=np.array([official[k]['y'] for k in ids]);base=np.array([official[k]['p'] for k in ids])
assert len(X)==6041 and len(T)==1971 and np.isfinite(X).all() and np.isfinite(T).all(), 'historical training or replay cohort changed; no silent deployment'
print('COHORT',json.dumps({'train':len(X),'test':len(T),'excluded':dict(checks),'class_counts':np.bincount(y).tolist()}),flush=True)
lr=make_pipeline(StandardScaler(),LogisticRegression(C=.2,max_iter=500)).fit(X,y)
tree=HistGradientBoostingClassifier(max_iter=140,max_leaf_nodes=12,min_samples_leaf=70,l2_regularization=8,learning_rate=.05,random_state=12).fit(X,y)
def stat(p,mask=None):
    if mask is None:mask=np.ones(len(actual),bool)
    z=p[mask];a=actual[mask];n=len(a)
    if not n:return {'n':0,'wins':0}
    side=np.where(z[:,0]>=z[:,2],0,2);conf=z[np.arange(n),side]
    return {'n':n,'wins':int((side==a).sum()),'rate':float((side==a).mean()),'draw_losses':int((a==1).sum()),'three_way_accuracy':float((z.argmax(1)==a).mean()),'brier':float(np.mean(np.sum((z-np.eye(3)[a])**2,axis=1))),'logloss':float(-np.log(np.maximum(z[np.arange(n),a],1e-10)).mean()),'mean_team_conf':float(conf.mean())}
def evaluate(p):
    conf=p[:,[0,2]].max(1)
    return {'all':stat(p),'thresholds':{str(c):stat(p,conf>=c) for c in [.5,.6,.7,.8,.9]}}
def paired(p,reference=None):
    if reference is None:reference=base
    err=np.sum((p-np.eye(3)[actual])**2,axis=1)-np.sum((reference-np.eye(3)[actual])**2,axis=1)
    days=defaultdict(list)
    for i,k in enumerate(ids):days[official[k]['f']['date']].append(i)
    blocks=list(days.values());rng=np.random.default_rng(16);v=[]
    for _ in range(2000):
        ix=np.concatenate([blocks[i] for i in rng.integers(len(blocks),size=len(blocks))]);v.append(err[ix].mean())
    return {'brier_delta_ci95':np.quantile(v,[.025,.975]).tolist(),'dates':len(blocks)}
# Factorize H/D/A into P(draw) and P(home | decisive).
# Team-win ordering then comes from a model trained specifically
# to distinguish the winner among decisive matches. Draws remain
# losses for selected-team moneylines in the full evaluation.
decisive=y!=1
outcome_head=make_pipeline(StandardScaler(),LogisticRegression(C=.2,max_iter=500)).fit(X[decisive],(y[decisive]==0).astype(int))
def draw_features(z):
    # Symmetric mismatch and total attacking/defensive conditions;
    # the historical input vector has 12 features per side.
    assert z.shape[1]==29
    H,A=z[:,:12],z[:,12:24]
    return np.c_[z,np.abs(H-A),H+A,np.abs(z[:,25]-z[:,26]),z[:,25]+z[:,26]]
draw_head=make_pipeline(StandardScaler(),LogisticRegression(C=.2,max_iter=500)).fit(draw_features(X),(y==1).astype(int))
d=draw_head.predict_proba(draw_features(T))[:,1]
w=outcome_head.predict_proba(T)[:,1]
p=np.c_[(1-d)*w,d,(1-d)*(1-w)]
assert np.isfinite(p).all() and np.max(np.abs(p.sum(1)-1))<1e-10
models={'frozen_incumbent':base,'direct_logistic':lr.predict_proba(T),'direct_nonlinear':tree.predict_proba(T),'draw_hurdle':p}
members=['direct_logistic','direct_nonlinear','draw_hurdle']
models['equal_combination']=np.mean([models[k] for k in members],axis=0)
models['logistic_hurdle_pair']=.5*(models['direct_logistic']+models['draw_hurdle'])
for v in models.values():assert np.max(np.abs(v.sum(1)-1))<.00031
votes=np.stack([np.where(models[k][:,0]>=models[k][:,2],0,2) for k in members])
agree=np.all(votes==votes[:1],axis=0)
comb=models['equal_combination'];conf=comb[:,[0,2]].max(1)
# Exact historical parity check before publication.
assert stat(models['equal_combination'])['wins']==988
assert abs(stat(models['equal_combination'])['brier']-.6113719865125165)<1e-5
assert stat(models['direct_logistic'])['wins']==970
print('LIVE_PARITY_PASS',len(X),len(T),flush=True)
def predict(T):
    d=draw_head.predict_proba(draw_features(T))[:,1]
    w=outcome_head.predict_proba(T)[:,1]
    return (lr.predict_proba(T)+tree.predict_proba(T)+np.c_[(1-d)*w,d,(1-d)*(1-w)])/3
def fixture_eligible(f,asof):
    if f['date']<asof[:10]:return False
    t=f.get('sourceListedKickoffUtc')
    if t:
        try:return t[:10]==f['date'] and (datetime.fromisoformat(t.replace('Z','+00:00'))-datetime.fromisoformat(asof.replace('Z','+00:00'))).total_seconds()>5400
        except (ValueError,TypeError):return False
    return f['date']>asof[:10]
assert fixture_eligible({'date':'2026-12-16','sourceListedKickoffUtc':'2026-12-16T12:00:00Z'},'2026-12-16T03:00:00Z')
assert not fixture_eligible({'date':'2026-12-16'},'2026-12-16T03:00:00Z')
assert not fixture_eligible({'date':'2026-12-16','sourceListedKickoffUtc':'2026-12-16T04:00:00Z'},'2026-12-16T03:00:00Z')
by=defaultdict(list)
for f in current['forecasts']:
    if fixture_eligible(f,now) and f['league'] in all_raw:
        k=hashlib.sha256(json.dumps([f['league'],f['season'],f['date'],f['home'],f['away']],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()[:32]
        by[f['league']].append((today,k,f))
forecasts=[]
originals=LIVE/'originals';gradesdir=LIVE/'grades'
originals.mkdir(exist_ok=True);gradesdir.mkdir(exist_ok=True)
for l,qs in sorted(by.items()):
    # Do not include current-day results, or results unavailable at capture.
    rs=[r for r in all_raw[l] if r['date']<today]
    fdict={k:f for d,k,f in qs}
    zz=[(k,x) for typ,k,x in design(rs,qs) if typ=='test']
    if not zz:continue
    pp=predict(np.stack([x for k,x in zz]))
    assert np.isfinite(pp).all() and (pp>=0).all() and np.max(abs(pp.sum(1)-1))<1e-10
    for (k,x),p in zip(zz,pp):
        f=fdict[k];old=f['probabilities'].copy()
        new=dict(f,probabilities=dict(old,home=float(p[0]),draw=float(p[1]),away=float(p[2])),mostLikely=['H','D','A'][int(p.argmax())],moneylineModelVersion='SOCCER_ML_ENSEMBLE_V2',moneylineCapturedAt=now,originalMoneyline={s:old[s] for s in ['home','draw','away']})
        forecasts.append(new)
        if today<f['date']<=(date.fromisoformat(today)+timedelta(days=2)).isoformat():
            path=originals/(k+'.json')
            if not path.exists():
                rec={'id':k,'captured_at_utc':now,'model_version':'SOCCER_ML_ENSEMBLE_V2','source_results_sha256':source_hash[l],'source_fixtures_sha256':live_sources[l]['fixturesSha256'],'forecast':new}
                with path.open('x') as fp:json.dump(rec,fp,indent=2);fp.write('\n')
# Grade immutable first-seen v2 predictions only; original incumbent is paired.
lookup={key(r):r for l,rs in all_raw.items() for r in rs if r['date']<today}
for path in originals.glob('*.json'):
    rec=json.loads(path.read_text());f=rec['forecast'];assert rec['captured_at_utc'][:10]<f['date']
    out=gradesdir/path.name;r=lookup.get(key(f))
    if out.exists() or r is None:continue
    y=outcome(r['h'],r['a'])
    def evalp(p):
        a=np.array([p[s] for s in ['home','draw','away']]);side=0 if a[0]>=a[2] else 2
        return {'hit':bool(side==y),'p':float(a[side]),'brier':float(np.sum((a-np.eye(3)[y])**2)),'logloss':float(-np.log(max(a[y],1e-10)))}
    with out.open('x') as fp:json.dump({'id':rec['id'],'date':f['date'],'actual':y,'home_goals':r['h'],'away_goals':r['a'],'model':evalp(f['probabilities']),'incumbent':evalp(f['originalMoneyline'])},fp,indent=2);fp.write('\n')
assert len(forecasts)>=max(5,int(current['forecast_count']*.6)), 'insufficient live source hash reconciliation'
assert len({key(f) for f in forecasts})==len(forecasts)
forecast_lookup={key(f):f for f in forecasts}
# Keep first-seen predictions separate from live refreshed board.
g=[json.loads(p.read_text()) for p in gradesdir.glob('*.json')]
def summary(k):
    return {'n':len(g),'wins':sum(x[k]['hit'] for x in g),'thresholds':{str(t):{'n':sum(x[k]['p']>=t for x in g),'wins':sum(x[k]['p']>=t and x[k]['hit'] for x in g)} for t in [.6,.7,.8,.9]}}
def eastern_day(t):return datetime.fromisoformat(t.replace('Z','+00:00')).astimezone(ZoneInfo('America/New_York')).date().isoformat()
et_dates=Counter(eastern_day(f['sourceListedKickoffUtc']) for f in forecasts if f.get('sourceListedKickoffUtc'))
unknown_dates=Counter(f['date'] for f in forecasts if not f.get('sourceListedKickoffUtc'))
out={'display_time_zone':'America/New_York','asof_calendar_day_et':eastern_day(now),'forecast_counts_by_eastern_day':dict(sorted(et_dates.items())),'kickoff_unknown_counts_by_utc_source_date':dict(sorted(unknown_dates.items())),'schema':'soccer-moneyline-live-v2','model_version':'SOCCER_ML_ENSEMBLE_V2','generated_at_utc':now,'training_cutoff':cutoff,'training_n':len(X),'historical_parity_n':len(T),'forecast_count':len(forecasts),'same_utc_day_source_listed_count':sum(f['date']==today for f in forecasts),'same_day_excluded_from_prospective_grading':True,'source_forecast_count':current['forecast_count'],'forecasts':forecasts,'prospective':{'model':summary('model'),'incumbent':summary('incumbent')},'guardrails':{'official_bets':0,'calibrated':False,'goal_markets_unchanged':True}}
(LIVE/'board.json').write_text(json.dumps(out,indent=2)+'\n')
print('LIVE_MONEYLINE_V2',json.dumps({k:v for k,v in out.items() if k!='forecasts'}),flush=True)
