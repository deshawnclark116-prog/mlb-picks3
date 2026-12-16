"""Frozen worldwide winner/draw ranking shadow. No production board edits."""
import json,csv,io,math,hashlib
from pathlib import Path
from datetime import date,datetime,timezone,timedelta
from collections import defaultdict,Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request,urlopen
import numpy as np
from scipy.special import i0e
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
ROOT=Path('frozen_audit/docs/soccer_wide')
V2=Path('docs/soccer_moneyline_v2')
OUT=Path('docs/soccer_winner_draw_shadow_v1')
ORIG=OUT/'originals'
ORIG.mkdir(parents=True,exist_ok=True)
NOW=datetime.now(timezone.utc).isoformat()
TODAY=NOW[:10]
PIN='80da1f8e1ada63dcdd34ad2fb8296afdf06fd464'
def key(r):return (r['league'],r['date'],r['home'],r['away'])
def read(p):return json.loads(p.read_text())
def fetch(task):
    l,u=task
    try:
        assert u.startswith('https://raw.githubusercontent.com/oladeeayo/open-matchday/')
        with urlopen(Request(u,headers={'User-Agent':'soccer-shadow-research'}),timeout=35) as f:raw=f.read(1500001)
        assert len(raw)<1500001
        rs=[];seen=set()
        for r in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
            h,a=int(r['ft_home']),int(r['ft_away'])
            d=date.fromisoformat(r['date']).isoformat()
            z={'league':l,'date':d,'home':r['home'],'away':r['away'],'h':h,'a':a}
            assert key(z) not in seen and r['source'] and z['home']!=z['away'] and 0<=h<=35 and 0<=a<=35
            seen.add(key(z));rs.append(z)
        return l,rs,hashlib.sha256(raw).hexdigest(),None
    except Exception as e:return l,[],None,str(e)[:180]
frozen=read(ROOT/'board.json')
oldgrades={p.stem for p in (ROOT/'grades').glob('*.json')}
oldorig=[read(p) for p in (ROOT/'originals').glob('*.json') if p.stem in oldgrades]
assert len(oldorig)==len(oldgrades)==1982
cutoff=min(x['captured_at_utc'][:10] for x in oldorig)
training_leagues={x['forecast']['league'] for x in oldorig}
def structures(rs,qs):
    from collections import deque
    teams=defaultdict(lambda:deque(maxlen=24))
    league=deque(maxlen=240)
    dates=defaultdict(list);requests=defaultdict(list)
    for r in rs:
        dates[r['date']].append(r)
        if r['date']<cutoff:
            requests[(date.fromisoformat(r['date'])-timedelta(days=1)).isoformat()].append(('train',key(r),r))
    for d,k,f in qs:requests[d].append(('test',k,f))
    def summarize(h,venue,prior):
        if not h:return prior.copy()
        z=np.array([x[:8] for x in h],float)
        w=.93**np.arange(len(z)-1,-1,-1)
        w*=np.array([1. if x[8]==venue else .55 for x in h])
        return (w@z+5*prior)/(w.sum()+5)
    out=[]
    for d in sorted(set(dates)|set(requests)):
        # league context from previously completed days, with shrinkage
        L=np.array(league,float)
        meanH=(14*1.46+L[:,0].sum())/(14+len(L)) if len(L) else 1.46
        meanA=(14*1.16+L[:,1].sum())/(14+len(L)) if len(L) else 1.16
        ld=(20*.26+(L[:,0]==L[:,1]).sum())/(20+len(L)) if len(L) else .26
        for typ,k,r in requests[d]:
            H,A=teams[r['home']],teams[r['away']]
            if typ=='train' and (len(H)<4 or len(A)<4 or len(league)<45):continue
            ph=np.array([meanH,meanA,ld,.25,.25,.08,.46,.32])
            pa=np.array([meanA,meanH,ld,.25,.25,.08,.46,.32])
            h=summarize(H,1,ph);a=summarize(A,0,pa)
            # Attack/defense interaction predicts scoring intensity, not result.
            mh=np.clip(h[0]*a[1]/meanH,.15,5.)
            ma=np.clip(a[0]*h[1]/meanA,.15,5.)
            v=2*math.sqrt(mh*ma)
            collision=float(math.exp(v-mh-ma)*i0e(v))
            p00=math.exp(-mh-ma);p11=p00*mh*ma
            # Team empirical draw rates, clean sheets, failed scoring, narrow
            # matches, low totals and league-specific base rate.
            out.append((typ,k,np.r_[h,a,np.abs(h-a),mh,ma,mh+ma,abs(mh-ma),collision,p00,p11,ld,meanH,meanA,math.log1p(len(H)),math.log1p(len(A))]))
        for r in dates[d]:
            h,a=r['h'],r['a'];league.append((h,a))
            for t,g,c,v in [(r['home'],h,a,1),(r['away'],a,h,0)]:
                teams[t].append((g,c,int(g==c),int(g==0),int(c==0),int(g==c==0),int(abs(g-c)<=1),int(g+c<=1),v))
    return out

sources={x['competition']:x['resultsUrl'] for x in frozen['source_receipts']}
tasks=[(l,sources[l].replace('/master/',f'/{PIN}/')) for l in sorted(training_leagues)]
with ThreadPoolExecutor(max_workers=8) as pool: data=list(pool.map(fetch,tasks))
tr=[];ty=[];hashes={};errors={}
for l,rs,sha,e in data:
    if e:errors[l]=e;continue
    hashes[l]=sha
    lookup={key(r):int(r['h']==r['a']) for r in rs}
    for typ,k,x in structures(rs,[]):
        if typ=='train':tr.append(x);ty.append(lookup[k])
Z=np.stack(tr);zy=np.array(ty)
assert len(Z)==6041 and np.isfinite(Z).all(),json.dumps({'train':len(Z),'errors':errors})
# Fix exact source version, feature definition, hyperparameters and training order.
fingerprint=hashlib.sha256(Z.astype('<f8').tobytes()+zy.astype('<i8').tobytes()).hexdigest()
meta={'source_commit':PIN,'cutoff':cutoff,'n':len(Z),'fingerprint':fingerprint,'source_hashes':hashes}
mp=OUT/'training.json'
if mp.exists():assert read(mp)==meta,'training drift'
else:mp.write_text(json.dumps(meta,indent=2)+'\n')
lr=make_pipeline(StandardScaler(),LogisticRegression(C=.2,max_iter=500)).fit(Z,zy)
tree=HistGradientBoostingClassifier(max_iter=140,max_leaf_nodes=12,min_samples_leaf=70,l2_regularization=8,learning_rate=.05,random_state=12).fit(Z,zy)
# Only genuine pre-match V2 receipts. Do not reconstruct historical shadows
# after the fixture date, even if original V2 probabilities were frozen.
wide=read(Path('docs/soccer_wide/board.json'))
live_urls={x['competition']:x['resultsUrl'] for x in wide['source_receipts']}
candidates=defaultdict(list)
for p in sorted((V2/'originals').glob('*.json')):
    r=read(p);f=r['forecast']
    if (ORIG/p.name).exists() or f['date']<=TODAY:continue
    assert r['id']==p.stem and r['captured_at_utc'][:10]<f['date']
    if f['league'] in live_urls:candidates[f['league']].append(r)
with ThreadPoolExecutor(max_workers=8) as pool:
    fresh=list(pool.map(fetch,[(l,live_urls[l]) for l in sorted(candidates)]))
skipped=Counter();new=0
for l,rs,sha,e in fresh:
    if e:skipped['source_error']+=len(candidates[l]);continue
    qs=[];records={}
    for r in candidates[l]:
        if sha!=r['source_results_sha256']:
            skipped['receipt_hash_mismatch']+=1;continue
        qs.append((r['captured_at_utc'][:10],r['id'],r['forecast']))
        records[r['id']]=r
    if not qs:continue
    feats=[(k,x) for typ,k,x in structures(rs,qs) if typ=='test']
    assert len(feats)==len(qs)
    for k,x in feats:
        r=records[k];f=r['forecast'];p=f['probabilities'];o=f['originalMoneyline']
        h,d,a=[float(p[s]) for s in ('home','draw','away')]
        assert abs(h+d+a-1)<.00031 and h+a>0
        strength=max(h,a)/(h+a)
        collision=float(x[28])
        q=(float(lr.predict_proba(x[None,:])[0,1])+float(tree.predict_proba(x[None,:])[0,1])+collision)/3
        scores={'winner_only':strength,'live_ensemble':max(h,a),'original_draw_risk':strength*(1-float(o['draw'])),'structural_draw_risk':strength*(1-q),'score_collision':strength*(1-collision),'structural_plus_live':strength*(1-(q+d)/2)}
        rec={'id':k,'captured_at_utc':NOW,'v2_captured_at_utc':r['captured_at_utc'],'date':f['date'],'league':l,'home':f['home'],'away':f['away'],'source_results_sha256':sha,'winner_side':0 if h>=a else 2,'scores':scores,'draw_probabilities':{'live':d,'structural':q,'collision':collision,'original':float(o['draw'])}}
        with (ORIG/(k+'.json')).open('x') as fp:json.dump(rec,fp,indent=2);fp.write('\n')
        new+=1
# Grade on exact immutable V2 result ledger. Same cohort and equal volumes.
rows=[]
for p in sorted(ORIG.glob('*.json')):
    r=read(p);g=V2/'grades'/p.name
    assert r['captured_at_utc'][:10]<r['date']
    if not g.exists():continue
    a=read(g);assert a['id']==r['id'] and a['date']==r['date']
    rows.append({**r,'actual':a['actual']})
def compare(rows):
    res={}
    for name in ['winner_only','live_ensemble','original_draw_risk','structural_draw_risk','score_collision','structural_plus_live']:
        res[name]={}
        for share in [.1,.2,.25,.5,1.]:
            n=round(len(rows)*share)
            z=sorted(rows,key=lambda r:(-r['scores'][name],r['id']))[:n]
            res[name][str(share)]={'n':n,'wins':sum(r['winner_side']==r['actual'] for r in z),'draw_losses':sum(r['actual']==1 for r in z),'other_losses':sum(r['actual']!=1 and r['winner_side']!=r['actual'] for r in z)}
    return res
summary={'schema':'soccer-winner-draw-shadow-v1','generated_at_utc':NOW,'new_captures':new,'captured':len(list(ORIG.glob('*.json'))),'graded':len(rows),'graded_dates':len(set(r['date'] for r in rows)),'graded_competitions':len(set(r['league'] for r in rows)),'skipped':dict(skipped),'comparisons':compare(rows),'status':'RESEARCH_ONLY_NOT_PROMOTED','promotion_minimum':{'graded_matches':1000,'distinct_match_dates':30}}
# Evaluate daily ranked slates, not just whichever results arrived first.
# Every member was captured before its match date; seal membership after
# the date starts and never admit retrospective or newly discovered matches.
SLATES=OUT/'daily_slates'
SLATES.mkdir(exist_ok=True)
methods=['winner_only','live_ensemble','original_draw_risk','structural_draw_risk','score_collision','structural_plus_live']
byday=defaultdict(list)
for p in sorted(ORIG.glob('*.json')):
    r=read(p);assert r['captured_at_utc'][:10]<r['date']
    byday[r['date']].append(r)
def seal(day,rs):
    n=len(rs)
    result={'date':day,'members':sorted(r['id'] for r in rs),'selections':{}}
    for method in methods:
        ordered=sorted(rs,key=lambda r:(-r['scores'][method],r['id']))
        result['selections'][method]={str(f):[r['id'] for r in ordered[:max(1,math.ceil(n*f))]] for f in [.1,.25,.5]}
    return result
def tally(ids,results,records):
    return np.array([len(ids),sum(records[k]['winner_side']==results[k] for k in ids),sum(results[k]==1 for k in ids)],dtype=int)
completed=[]
waiting=[]
for day,rs in sorted(byday.items()):
    if day>TODAY:continue
    path=SLATES/(day+'.json')
    fresh=seal(day,rs)
    if path.exists():
        slate=read(path)
        assert slate==fresh,'sealed slate membership or ranking changed'
    else:
        slate=fresh
        with path.open('x') as fp:json.dump(slate,fp,indent=2);fp.write('\n')
    records={r['id']:r for r in rs};results={}
    for k in slate['members']:
        p=V2/'grades'/(k+'.json')
        if not p.exists():continue
        g=read(p);assert g['date']==day and g['id']==k and g['actual'] in [0,1,2]
        results[k]=g['actual']
    if len(results)!=len(records):
        waiting.append({'date':day,'n':len(records),'graded':len(results)})
        continue
    completed.append({'date':day,'n':len(records),'competitions':sorted({r['league'] for r in rs}),'counts':{m:{f:tally(ids,results,records).tolist() for f,ids in slate['selections'][m].items()} for m in methods}})
# Synthetic guard: an unavailable result must not shrink the ranked slate.
example=[{'id':'a','winner_side':0,'scores':dict.fromkeys(methods,.8)},{'id':'b','winner_side':2,'scores':dict.fromkeys(methods,.5)}]
assert seal('test',example)['selections']['winner_only']['0.25']==['a']
def aggregate_daily(days):
    out={}
    for method in methods:
        out[method]={}
        for f in ['0.1','0.25','0.5']:
            v=np.array([d['counts'][method][f] for d in days],dtype=int).reshape(-1,3)
            n,w,d=map(int,v.sum(axis=0))
            item={'n':n,'wins':w,'draw_losses':d,'other_losses':n-w-d}
            if len(days)>=10:
                base=np.array([d['counts']['winner_only'][f] for d in days])
                assert np.array_equal(v[:,0],base[:,0])
                rng=np.random.default_rng(731)
                ix=rng.integers(0,len(days),size=(2000,len(days)))
                denominators=v[ix,0].sum(axis=1)
                diff=(v[ix,1:]-base[ix,1:]).sum(axis=1)/denominators[:,None]
                item['vs_winner_only_delta_ci95']=np.quantile(diff,[.025,.975],axis=0).tolist()
            out[method][f]=item
    return out
summary['capture_coverage']={'competitions':len({r['league'] for rs in byday.values() for r in rs}),'dates':{d:len(rs) for d,rs in sorted(byday.items())}}
summary['sealed_daily_validation']={'complete_dates':len(completed),'complete_matches':sum(x['n'] for x in completed),'waiting_slates':waiting,'daily_comparisons':aggregate_daily(completed),'primary_comparison':'structural_draw_risk vs winner_only, daily top 25%','secondary_checks':'daily top 10%, daily top 50%, draw-loss delta, live ensemble comparator','gate_status':'COLLECTING' if len(completed)<30 or sum(x['n'] for x in completed)<1000 else 'READY_FOR_REVIEW_NOT_AUTOPROMOTED'}
(OUT/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
print('SHADOW_RESULT '+json.dumps(summary),flush=True)
