"""Strict date-barrier NBA opportunity correction audit of archived V5 candidates."""
import json, math, collections, argparse
import numpy as np
MARKETS=["three_pointers_made","rebounds","assists","points"]
def clip(v,a,b): return max(a,min(b,v))
def logit(p):
    p=clip(p,.01,.99);return math.log(p/(1-p))
def sig(z):return 1/(1+np.exp(-np.clip(z,-35,35)))
def feats(r,mode):
    o=r.get('opp') or {};m=r['m'];t=r['t'];mins=r.get('min') or 0;proj=r.get('proj') or 0
    a=max(.1,mins*(o.get('three_attempts_per36') or 0)/36)
    opp=a if m==MARKETS[0] else mins*(o.get('rebounds_per36') or 0)/36 if m==MARKETS[1] else mins*(o.get('assists_per36') or 0)/36 if m==MARKETS[2] else mins*(o.get('fga_per36') or 0)*2/36
    inds=[float(m==x) for x in MARKETS]
    base=[1,*inds[:3]]
    if mode=="market":return base
    basic=[logit(r['p'])-.75,clip(math.log(max(.1,opp)/t),-2,2),clip((mins-(o.get('recent_minutes_per_game') or mins))/8,-1.5,1.5),inds[0]*clip((a-5)/3,-1.5,1.5),inds[0]*clip((proj/a-.35)*10,-2,2)]
    if mode=="opp":return base+basic
    # Market-specific slope interactions, stronger regularization to avoid unstable small samples.
    wide=clip(((r.get('p90') or 0)-(r.get('p10') or 0))/max(t,1),0,4)-1
    implied=clip(proj/t-1,-1,2)
    role=clip((mins-28)/10,-2,2)
    share=[clip((o.get(k) or 0)/10,0,2) for k in ('three_attempts_per36','rebounds_per36','assists_per36','fga_per36')]
    # No actuals, observed minutes, game result or injury outcome enters the features.
    return base+basic+[wide,implied,role]+[i*x for i in inds for x in (basic[0],basic[1],basic[2],wide,implied,role)]+[i*x for i,x in zip(inds,share)]
def fit(train,mode,reg):
    rr=[r for g in train for r in g['rows']]
    X=np.array([feats(r,mode) for r in rr]); off=np.array([logit(r['p']) for r in rr]); y=np.array([r['y'] for r in rr]); w=np.zeros(X.shape[1])
    for _ in range(20):
        p=sig(off+X@w); grad=X.T@(p-y)/len(y)+reg*w
        H=(X.T*(p*(1-p)))@X/len(y)+reg*np.eye(len(w))
        step=np.linalg.solve(H,grad);w-=step
        if np.linalg.norm(step)<1e-7:break
    return w
def scores(g,mode,w=None):
    if mode=='rank':return np.array([r['p'] for r in g['rows']]),np.arange(len(g['rows']))
    p=np.array([r['p'] for r in g['rows']])
    if w is not None:p=sig(np.array([logit(r['p']) for r in g['rows']])+np.array([feats(r,mode) for r in g['rows']])@w)
    return p,np.argsort(-p,kind='stable')
def summary(out):
    n=sum(z['n'] for z in out); h=sum(z['h'] for z in out);b=sum(z['brier_sum'] for z in out);m=sum(z['m'] for z in out)
    cats=collections.defaultdict(lambda:[0,0])
    for z in out:
        for k,v in z['cats'].items():
            cats[k][0]+=v[0];cats[k][1]+=v[1]
    return {'games':len(out),'hits':h,'n':n,'acc':h/n,'brier':b/m,'perfect':sum(z['perfect'] for z in out),'cats':dict(cats)}
def grade(g,p,idx):
    y=np.array([r['y'] for r in g['rows']]); ix=idx[:4];h=int(y[ix].sum());cat=collections.defaultdict(lambda:[0,0])
    for i in ix:cat[g['rows'][i]['m']][0]+=int(y[i]);cat[g['rows'][i]['m']][1]+=1
    return {'id':g['id'],'day':g['day'],'h':h,'n':len(ix),'brier_sum':float(((p-y)**2).sum()),'m':len(y),'perfect':int(h==4),'cats':dict(cat),'picks':[g['rows'][i]['player']+' '+g['rows'][i]['m']+' '+str(g['rows'][i]['t']) for i in ix]}
def main():
    ap=argparse.ArgumentParser();ap.add_argument('input');ap.add_argument('--output',default='walk_forward_results.json');args=ap.parse_args()
    games=[json.loads(x) for x in open(args.input)]
    assert len({g['id'] for g in games})==len(games)
    games=[g for g in games if len(g['rows'])>=10 and all(r.get('opp') and r.get('min') is not None and r.get('proj') is not None for r in g['rows'])]
    days=sorted({g['day'] for g in games});spec={'rank':('rank',None),'probability':('p',None),'market':('market',.035),'opportunity':('opp',.035),'opportunity_stable':('opp',.1),'market_specific':('wide',.1),'market_specific_stable':('wide',.25)}
    res={k:[] for k in spec};folds=[]
    for day in days:
        train=[g for g in games if g['day']<day]
        if len(train)<40:continue
        today=[g for g in games if g['day']==day];folds.append({'day':day,'train_games':len(train),'test_games':len(today)})
        for label,(mode,reg) in spec.items():
            w=fit(train,mode,reg) if reg else None
            for g in today:res[label].append(grade(g,*scores(g,mode,w)))
    # Latest 15 exact frozen cards tested separately, also fit on earlier dates only.
    frozen={g['id'] for g in games if g.get('frozen')}
    result={'eligible_games':len(games),'folds':folds,'summary':{k:summary(v) for k,v in res.items()},
      'early':{k:summary([z for z in v if z['day']<'2026-12-01']) for k,v in res.items()},
      'late':{k:summary([z for z in v if z['day']>='2026-12-01']) for k,v in res.items()},
      'recent_frozen':{k:summary([z for z in v if z['id'] in frozen]) for k,v in res.items()},'per_game':res}
    with open(args.output,'w') as f:json.dump(result,f,indent=2)
    print(json.dumps({k:v for k,v in result.items() if k!='per_game' and k!='folds'},indent=2))
if __name__=='__main__':main()
