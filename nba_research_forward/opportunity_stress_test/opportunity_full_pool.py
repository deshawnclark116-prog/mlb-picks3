"""Train and evaluate on full archived ranked pool, with chronological expanding windows."""
import json, numpy as np, collections
from opportunity_walk_forward import logit, sig, feats, grade, summary, clip, MARKETS

def x(r,mode):
    if mode!='direct':return feats(r,mode)
    o=r.get('opp') or {}; mins=r['min']; t=r['t'];m=r['m']
    inds=[float(m==k) for k in MARKETS]
    rate=o.get({'three_pointers_made':'three_attempts_per36','rebounds':'rebounds_per36','assists':'assists_per36','points':'fga_per36'}[m],0)
    opp=max(.1,mins*rate/36)
    if m=='three_pointers_made':opp*=.36
    if m=='points':opp*=2
    raw=[clip(np.log(opp/t),-3,3),clip(np.log(max(.1,r['proj'])/t),-3,3),clip((mins-28)/10,-2,2),clip((mins-(o.get('recent_minutes_per_game') or mins))/8,-2,2),clip(((r.get('p90') or 0)-(r.get('p10') or 0))/t,0,4)-1,clip(np.log(t),0,4)]
    return [1,*inds[:3],*raw,*[i*v for i in inds for v in raw]]
def offset(r,mode):return 0 if mode=='direct' else logit(r['p'])
def model(train,mode,reg):
    rows=[r for g in train for r in g['rows']]; X=np.array([x(r,mode) for r in rows]);off=np.array([offset(r,mode) for r in rows]);y=np.array([r['y'] for r in rows]);w=np.zeros(X.shape[1])
    for _ in range(30):
        p=sig(off+X@w);grad=X.T@(p-y)/len(y)+reg*w;H=(X.T*(p*(1-p)))@X/len(y)+reg*np.eye(len(w));step=np.linalg.solve(H,grad);w-=step
        if np.linalg.norm(step)<1e-7:break
    return w
def score(rows,mode,w):return sig(np.array([offset(r,mode) for r in rows])+np.array([x(r,mode) for r in rows])@w)
def main():
    games=[json.loads(l) for l in open('nba_audit_full.jsonl')];games=[g for g in games if len(g['rows'])>=10 and all(r.get('opp') and r.get('min') is not None and r.get('proj') is not None for r in g['rows'])]
    res=collections.defaultdict(list)
    for day in sorted(set(g['day'] for g in games)):
        train=[g for g in games if g['day']<day]
        if len(train)<40:continue
        today=[g for g in games if g['day']==day]
        for g in today:
            pool=g['rows'][:10]; g10={**g,'rows':pool};p=np.array([r['p'] for r in pool])
            for name,idx in [('rank',np.arange(len(pool))),('p_sort',np.argsort(-p,kind='stable'))]:res[name].append(grade(g10,p,idx))
            pfull=np.array([r['p'] for r in g['rows']])
            res['p_sort_full'].append(grade(g,pfull,np.argsort(-pfull,kind='stable')))
        for mode,reg in [('opp',.035),('wide',.1),('direct',.035)]:
            w=model(train,mode,reg)
            for g in today:
                p=score(g['rows'],mode,w)
                # Full pool only if at least 4 listed confirmed/expected starters.
                mask=np.array([r.get('starter') in ('CONFIRMED_STARTER','EXPECTED_STARTER') for r in g['rows']])
                ix=np.argsort(-p,kind='stable')
                res[mode+'_full'].append(grade(g,p,ix))
                res[mode+'_top10'].append(grade({**g,'rows':g['rows'][:10]},p[:10],np.argsort(-p[:10],kind='stable')))
                if mask.sum()>=4:
                    ix2=np.array([i for i in ix if mask[i]])
                else:ix2=ix
                res[mode+'_starter'].append(grade(g,p,ix2))
    result={k:summary(v) for k,v in res.items()};print(json.dumps(result,indent=2));json.dump({'summary':result,'per_game':res},open('opportunity_full_pool_results.json','w'),indent=2)
if __name__=='__main__':main()
