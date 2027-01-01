"""Same-key rolling out-of-time soccer feature ladder, noncommercial diagnostics.
No post-match features: reconstruct only through capture calendar date minus 2 days.
Source snapshots are retrospective, not independently proven available pregame.
"""
import argparse,collections,concurrent.futures,csv,datetime as dt,hashlib,io,json,math
from pathlib import Path
from urllib.request import Request,urlopen
import numpy as np
from scripts.soccer_joint_shot_research import TOP,START,date,asof,num,design,fit,forecast

ARMS={'goals': [0,1,2,8,9], 'shots':[0,1,2,5,6,8,9,12,13],
      'shots_sot':[0,1,2,3,4,5,6,8,9,10,11,12,13],
      'shots_sot_rest':list(range(15)), 'joint_dc':list(range(15))}

def week(d):return (date(d)-dt.timedelta(days=date(d).weekday())).isoformat()
def result(r):return [num(r.get('ft_home')),num(r.get('ft_away'))]
def goals_design(hist,h,a,d):
    def prof(t):
        prior=[r for r in hist[t] if r[0]<=asof(d)][-10:]
        if len(prior)<4:return None
        w=.88**np.arange(len(prior)-1,-1,-1)
        z=(w@np.array([r[1:3] for r in prior])+3*np.array([1.4,1.4]))/(w.sum()+3)
        return z
    x,y=prof(h),prof(a)
    return None if x is None or y is None else np.array([[1,*x,*y],[0,*y,*x]])

def source(league,url,queries):
    if not url.startswith('https://raw.githubusercontent.com/oladeeayo/open-matchday/master/data/'):raise ValueError('source URL')
    cv=collections.Counter();excluded=collections.Counter()
    try:
        with urlopen(Request(url,headers={'User-Agent':'propedge-research'}),timeout=30) as f:raw=f.read(4_000_000)
        rs=list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
    except Exception as e:return dict(league=league,train=[],targets=[],excluded={'source_failure':len(queries)},source_error=type(e).__name__,coverage={})
    hist=collections.defaultdict(list);lookup={};train=[];goal_train=[]
    for r in sorted(rs,key=lambda x:x['date']):
        h,a,d=r['home'],r['away'],r['date'];y=result(r)
        if None in y:continue
        cv['results']+=1
        shots=[num(r.get(s+'_shots')) for s in ('home','away')];sot=[num(r.get(s+'_target')) for s in ('home','away')]
        red=[num(r.get(s+'_red')) for s in ('home','away')]
        valid=red==[0.,0.] and None not in shots+sot
        cv['both_shots_known_no_red']+=int(valid)
        cv['both_xg']+=int(all(num(r.get(s+'_xg')) is not None for s in ('home','away')))
        x=design(hist,h,a,d)
        if x is not None:train.append((d,x,y))
        gx=goals_design(hist,h,a,d)
        if gx is not None:goal_train.append((d,gx,y))
        k=(d,h,a)
        if k in lookup:raise ValueError('duplicate source match '+league)
        lookup[k]=y
        for i,t in enumerate((h,a)):
            j=1-i;hist[t].append((d,y[i],y[j],0,0,sot[i],sot[j],shots[i],shots[j],valid))
    # Elo probability baseline: independent pregame league history and fixed
    # Davidson draw term, no outcome fitting on the evaluation keys.
    def elo(h,a,cutoff):
        rating=collections.defaultdict(lambda:1500.)
        for (d,home,away),y in lookup.items():
            if d>cutoff:break
            e=1/(1+10**((rating[away]-rating[home]-55)/400))
            s=1 if y[0]>y[1] else .5 if y[0]==y[1] else 0
            change=20*(s-e);rating[home]+=change;rating[away]-=change
        q=10**((rating[h]+55-rating[a])/400);v=np.array([q,.67*math.sqrt(q),1.]);return v/v.sum()
    targets=[];goal_targets=[]
    for o,g in queries:
        f=o['forecast'];k=(f['date'],f['home'],f['away']);y=[g['final_home_goals'],g['final_away_goals']]
        if lookup.get(k)!=y:excluded['source_final_mismatch']+=1;continue
        d=o['captured_at_utc'][:10];x=design(hist,k[1],k[2],d)
        p=np.array([f['probabilities'][s] for s in ('home','draw','away')])
        if not np.isfinite(p).all() or min(p)<0 or abs(p.sum()-1)>1e-4:excluded['invalid_probability']+=1;continue
        rec=dict(y=0 if y[0]>y[1] else 1 if y[0]==y[1] else 2,p=p,elo=elo(k[1],k[2],asof(d)),date=k[0],capture=d,league=league)
        gx=goals_design(hist,k[1],k[2],d)
        if gx is not None:goal_targets.append(dict(**rec,x=gx,has_shots=x is not None))
        if x is None:excluded['insufficient_causal_complete_shot_history']+=1;continue
        targets.append(dict(**rec,x=x))
    if len(targets)+sum(excluded.values())!=len(queries):raise ValueError('source row conservation')
    return dict(league=league,train=train,targets=targets,goal_train=goal_train,goal_targets=goal_targets,excluded=dict(excluded),coverage=dict(cv),source_sha256=hashlib.sha256(raw).hexdigest())

def score(rows):
    y=np.array([r['y'] for r in rows]);out={};losses={};base=(y==1).mean()
    for arm in ('incumbent','elo',*ARMS):
        p=np.array([r['arms'][arm] for r in rows]);loss=-np.log(p[np.arange(len(y)),y].clip(1e-8))
        losses[arm]=loss;dr=float(np.mean((p[:,1]-(y==1))**2))
        out[arm]=dict(ll=float(loss.mean()),brier=float(np.mean(np.sum((p-np.eye(3)[y])**2,axis=1))),
                      draw_brier=dr,draw_bss_eval_base_rate=1-dr/(base*(1-base)) if 0<base<1 else None)
    blocks=collections.defaultdict(list);deltas=losses['joint_dc']-losses['incumbent']
    for r,delta in zip(rows,deltas):blocks[r['date']].append(delta)
    a=np.array([[sum(x),len(x)] for x in blocks.values()]);ci=None
    if len(a)>1:
        rng=np.random.default_rng(6);q=a[rng.integers(len(a),size=(2000,len(a)))].sum(axis=1);ci=np.quantile(q[:,0]/q[:,1],[.025,.975]).tolist()
    return dict(n=len(rows),dates=len(a),leagues=len({r['league'] for r in rows}),scores=out,joint_vs_incumbent_date_cluster_ci=ci)

def score_fallback(rows):
    y=np.array([r['y'] for r in rows]);out={}
    for arm in ('incumbent','elo','goal_only'):
        p=np.array([r[arm] for r in rows]);out[arm]=dict(ll=float(-np.log(p[np.arange(len(y)),y].clip(1e-8)).mean()),
            brier=float(np.mean(np.sum((p-np.eye(3)[y])**2,axis=1))),draw_brier=float(np.mean((p[:,1]-(y==1))**2)))
    return dict(n=len(rows),leagues=len({r['league'] for r in rows}),scores=out)

def run(root):
    root=Path(root);b=json.loads((root/'board.json').read_text());sources={r['competition']:r['resultsUrl'] for r in b['source_receipts']}
    qs=collections.defaultdict(list);excluded=collections.Counter();total=0;top=0
    grades={p.stem:json.loads(p.read_text()) for p in (root/'grades').glob('*.json')}
    for p in sorted((root/'originals').glob('*.json')):
        g=grades.get(p.stem)
        if g is None:continue
        o=json.loads(p.read_text());f=o['forecast'];d=o['captured_at_utc'][:10]
        if d<START:continue
        total+=1;league=f['league']
        top+=int(league in TOP)
        if d>=f['date'] or g['original_captured_at_utc']!=o['captured_at_utc']:excluded['identity_time']+=1;continue
        if league not in sources:excluded['no_source']+=1;continue
        qs[league].append((o,g))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        batches=list(pool.map(lambda l:source(l,sources[l],qs[l]),sorted(qs)))
    train=sorted([r for v in batches for r in v['train']],key=lambda r:r[0]);targets=[r for v in batches for r in v['targets']]
    for v in batches:excluded.update(v['excluded'])
    windows=collections.defaultdict(list)
    for t in targets:windows[week(t['capture'])].append(t)
    scored=[];info={}
    for w,rows in sorted(windows.items()):
        cutoff=asof(w);tr=[r for r in train if r[0]<=cutoff]
        if len(tr)<100:excluded['insufficient_rolling_training']+=len(rows);continue
        x=np.array([r[1] for r in tr]);y=np.array([r[2] for r in tr]);models={name:fit(x[:,:,cols],y,name=='joint_dc') for name,cols in ARMS.items()}
        for r in rows:
            r['arms']={'incumbent':r['p'],'elo':r['elo'],**{k:forecast(r['x'][:,cols],models[k]) for k,cols in ARMS.items()}}
        scored.extend(rows);info[w]=dict(train=len(tr),cutoff=cutoff,rho=float(models['joint_dc'][-1][-1]),**score(rows))
    if len(scored)+sum(excluded.values())!=total:raise ValueError('global row conservation')
    if not scored:raise ValueError('no rolling matched evaluation')
    goal_training=sorted([r for v in batches for r in v.get('goal_train',[])],key=lambda r:r[0])
    goal_windows=collections.defaultdict(list)
    for v in batches:
        for r in v.get('goal_targets',[]):goal_windows[week(r['capture'])].append(r)
    fallback=[]
    for w,rr in sorted(goal_windows.items()):
        tr=[r for r in goal_training if r[0]<=asof(w)]
        if len(tr)<100:continue
        model=fit(np.array([r[1] for r in tr]),np.array([r[2] for r in tr]),False)
        for r in rr:fallback.append(dict(**r,incumbent=r['p'],goal_only=forecast(r['x'],model)))
    unshot=[r for r in fallback if not r['has_shots']]
    by_league={v['league']:dict(n_receipts=len(qs[v['league']]),n_eligible=len(v['targets']),excluded=v['excluded'],coverage=v['coverage'],source_sha256=v.get('source_sha256'),source_error=v.get('source_error')) for v in batches}
    return dict(total_december_graded_receipts=total,top5_receipts=top,exclusions=dict(excluded),overall=score(scored),
        top5=score([r for r in scored if r['league'] in TOP]) if any(r['league'] in TOP for r in scored) else None,
        other_leagues=score([r for r in scored if r['league'] not in TOP]) if any(r['league'] not in TOP for r in scored) else None,
        windows=info,goal_only_fallback_all=score_fallback(fallback) if fallback else None,goal_only_fallback_without_shots=score_fallback(unshot) if unshot else None,by_league=by_league,source_attribution='open-matchday aggregate results; live terms/latency not established',
        same_shot_history_for_all_ladder_arms=True,prospective=False,promotion_eligible=False)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    r=run(a.root);Path(a.out).write_text(json.dumps(r,indent=2));print('SOCCER_ROLLING_INTENSITY',json.dumps({k:v for k,v in r.items() if k!='by_league'},sort_keys=True))
