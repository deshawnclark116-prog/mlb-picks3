"""Walk-forward test of individual player/market historical forecast residuals."""
import collections,json,numpy as np
from opportunity_walk_forward import feats,logit,sig,grade,summary,fit,scores
def enrich(games):
    hist=collections.defaultdict(list); glob=collections.defaultdict(list)
    for day in sorted({g['day'] for g in games}):
        batch=[g for g in games if g['day']==day]
        for g in batch:
            for r in g['rows']:
                k=(r['pid'],r['m']);prev=hist[k][-12:];pp=glob[r['pid']][-24:]
                def residual(a,shrink):
                    if not a:return 0
                    weights=np.array([.9**i for i in range(len(a)-1,-1,-1)])
                    return float(np.dot(weights,[z[0]-z[1] for z in a])/(shrink+sum(weights)))
                r['player_hist']=[residual(prev,5),residual(prev[-4:],3),residual(pp,10),min(len(prev),12)/12]
        for g in batch:
            for r in g['rows']:
                hist[(r['pid'],r['m'])].append((r['y'],r['p']));glob[r['pid']].append((r['y'],r['p']))
    return games
def fx(r,mode):
    b=feats(r,'opp')
    if mode=='history':return b+[z*3 for z in r['player_hist'][:3]]+[r['player_hist'][3]]
    return b
def fit2(gs,mode,reg):
    rr=[r for g in gs for r in g['rows']]
    X=np.array([fx(r,mode) for r in rr]);off=np.array([logit(r['p']) for r in rr]);y=np.array([r['y'] for r in rr]);w=np.zeros(X.shape[1])
    for _ in range(20):
        p=sig(off+X@w);H=(X.T*(p*(1-p)))@X/len(y)+reg*np.eye(len(w))
        step=np.linalg.solve(H,X.T@(p-y)/len(y)+reg*w);w-=step
        if np.linalg.norm(step)<1e-7:break
    return w
games=[json.loads(l) for l in open('nba_audit_input.jsonl')];games=[g for g in games if len(g['rows'])>=10 and all(r.get('opp') and r.get('min') is not None and r.get('proj') is not None for r in g['rows'])];enrich(games)
res=collections.defaultdict(list)
for day in sorted({g['day'] for g in games}):
    tr=[g for g in games if g['day']<day]
    if len(tr)<40:continue
    for mode,reg in [('opp',.035),('history',.035),('history',.1)]:
        w=fit2(tr,mode,reg)
        for g in [g for g in games if g['day']==day]:
            p=sig(np.array([logit(r['p']) for r in g['rows']])+np.array([fx(r,mode) for r in g['rows']])@w)
            ix=np.argsort(-p,kind='stable')
            res[f'{mode}_{reg}'].append(grade(g,p,ix))
            if mode=='history' and reg==.035:
                # Diversity check avoids over-reliance on a single athlete.
                seen=set();unique=[]
                for i in ix:
                    if g['rows'][i]['pid'] not in seen:unique.append(i);seen.add(g['rows'][i]['pid'])
                res['history_unique_players'].append(grade(g,p,np.array(unique)))
result={k:summary(v) for k,v in res.items()};json.dump({'summary':result,'per_game':res},open('opportunity_player_history_results.json','w'),indent=2)
for k,v in result.items():print(k,v['hits'],v['n'],round(v['acc']*100,2),round(v['brier'],5),v['perfect'])
