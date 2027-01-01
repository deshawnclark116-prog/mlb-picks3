"""League-partially-pooled goals + shots intensity and full-score dependence.
Research only; all arms matched on frozen receipt keys, weekly 2-day embargo.
No production feed or promotion. The shared bivariate component preserves
marginal expected goals. Direct Skellam fits difference dispersion, not totals.
"""
import argparse,collections,concurrent.futures,json,math,hashlib
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
from scipy.special import gammaln,logsumexp,expit
from scipy.stats import skellam
from scripts.soccer_rolling_intensity_research import source,week
from scripts.soccer_joint_shot_research import TOP,START,asof,fit,forecast

def hierarchical(x,y,league):
    x=np.asarray(x,float);y=np.asarray(y,float);league=np.asarray(league)
    names=sorted(set(league));index={v:i for i,v in enumerate(names)}
    ids=np.array([index[v] for v in league]); L=len(names);n=len(y)
    c=x.reshape(-1,x.shape[-1]).mean(0);s=x.reshape(-1,x.shape[-1]).std(0).clip(.1)
    z=np.concatenate([np.ones((*x.shape[:2],1)),(x-c)/s],axis=-1)
    d=z.shape[-1];venue=np.array([1.,0.])
    def calc(b):
        u=b[d:d+L];v=b[d+L:]
        lin=z@b[:d]+u[ids,None]+v[ids,None]*venue
        eta=np.clip(lin,math.log(.15),math.log(5));m=np.exp(eta)
        error=(m-y)*(lin==eta)
        g=np.r_[np.einsum('nsi,ns->i',z,error),np.bincount(ids,weights=error.sum(1),minlength=L),np.bincount(ids,weights=error[:,0],minlength=L)]/n
        # Common population center; finite-data league effects shrink toward it.
        penalty=.025*np.sum(b[1:d]**2)+20/n*np.sum(b[d:]**2)
        g[1:d]+=.05*b[1:d];g[d:]+=40/n*b[d:]
        return float(np.mean(np.sum(m-y*eta+gammaln(y+1),axis=1))+penalty),g
    b=np.zeros(d+2*L);b[0]=math.log(1.4)
    opt=minimize(calc,b,jac=True,method='L-BFGS-B',bounds=[(-2,2)]*d+[(-.8,.8)]*(2*L),options={'maxiter':300})
    if not opt.success:raise ValueError('hierarchical fit: '+opt.message)
    def predict(xx,ll):
        xx=np.asarray(xx);z2=np.concatenate([np.ones((*xx.shape[:2],1)),(xx-c)/s],axis=-1)
        u=np.array([opt.x[d+index[v]] if v in index else 0 for v in ll])
        v=np.array([opt.x[d+L+index[q]] if q in index else 0 for q in ll])
        return np.exp(np.clip(z2@opt.x[:d]+u[:,None]+v[:,None]*venue,math.log(.15),math.log(5)))
    return predict

def diff_probs(h,a):
    h=np.asarray(h);a=np.asarray(a)
    d=skellam.pmf(0,h,a);away=skellam.cdf(-1,h,a)
    p=np.c_[1-d-away,d,away];p=np.clip(p,0,1)
    return p/p.sum(1,keepdims=True)

def covariates(lam):
    h,a=lam.T
    return np.c_[np.ones(len(h)),np.log((h+a)/2.8),np.abs(h-a)/(h+a)]

def common_component(lam,b):
    return .65*np.min(lam,axis=1)*expit(covariates(lam)@b)

def shared_fit(lam,y,pace):
    y=np.asarray(y,int);h,a=lam.T
    k=np.arange(int(np.max(np.min(y,axis=1)))+1)
    u=y[:,0,None]-k;v=y[:,1,None]-k;ok=(u>=0)&(v>=0)
    combin=-gammaln(np.maximum(u,0)+1)-gammaln(np.maximum(v,0)+1)-gammaln(k+1)
    def obj(b):
        z=common_component(lam,b);l=h-z;r=a-z
        logs=np.where(ok,combin+u*np.log(l[:,None])+v*np.log(r[:,None])+k*np.log(z[:,None]),-np.inf)
        return float(np.mean(l+r+z-logsumexp(logs,axis=1))+.01*np.sum(b[1:]**2))
    m=minimize(obj,[-3.,0.,0.],method='L-BFGS-B',bounds=[(-12,3),(-2,2) if pace else (0,0),(-2,2) if pace else (0,0)])
    if not m.success:raise ValueError('shared fit '+m.message)
    return m.x

def skellam_rates(lam,b):
    h,a=lam.T;diff=h-a
    # Positive component rates; preserve the expected score difference.
    scale=np.exp(np.clip(covariates(lam)@b,-.75,.75))
    total=np.maximum(np.abs(diff)+.10,(h+a)*scale)
    return (total+diff)/2,(total-diff)/2

def skellam_fit(lam,y):
    d=y[:,0]-y[:,1]
    def obj(b):
        h,a=skellam_rates(lam,b);return float(-np.mean(skellam.logpmf(d,h,a))+.02*np.sum(b[1:]**2))
    m=minimize(obj,[0.,0.,0.],method='L-BFGS-B',bounds=[(-.5,.5),(-1,1),(-1,1)])
    if not m.success:raise ValueError('Skellam fit '+m.message)
    return m.x

def summarize(rs):
    y=np.array([r['y'] for r in rs]);names=list(rs[0]['p']);scores={};ll={};db={}
    for k in names:
        p=np.array([r['p'][k] for r in rs]);ll[k]=-np.log(p[np.arange(len(y)),y].clip(1e-9));db[k]=(p[:,1]-(y==1))**2
        scores[k]=dict(ll=float(ll[k].mean()),brier=float(np.mean(np.sum((p-np.eye(3)[y])**2,axis=1))),draw_brier=float(db[k].mean()),draw_pred=float(p[:,1].mean()),draw_actual=float((y==1).mean()))
    dates=np.array([r['date'] for r in rs]);unique=sorted(set(dates));ci={}
    rng=np.random.default_rng(7);ix=rng.integers(len(unique),size=(2000,len(unique)))
    for k in names:
        if k=='joint_dc':continue
        ci[k]={}
        for metric,v in [('ll',ll),('draw_brier',db)]:
            a=np.array([[sum((v[k]-v['joint_dc'])[dates==d]),sum(dates==d)] for d in unique]);q=a[ix].sum(1)
            ci[k][metric]=np.quantile(q[:,0]/q[:,1],[.025,.975]).tolist() if len(unique)>1 else None
    return dict(n=len(rs),dates=len(unique),leagues=len(set(r['league'] for r in rs)),scores=scores,delta_vs_joint_dc_date_cluster_ci=ci)

def run(root):
    root=Path(root);board=json.loads((root/'board.json').read_text());sources={r['competition']:r['resultsUrl'] for r in board['source_receipts']}
    queries=collections.defaultdict(list);grades={p.stem:json.loads(p.read_text()) for p in (root/'grades').glob('*.json')}
    for p in sorted((root/'originals').glob('*.json')):
        g=grades.get(p.stem)
        if g is None:continue
        o=json.loads(p.read_text());f=o['forecast'];d=o['captured_at_utc'][:10]
        if d<START or d>=f['date'] or g['original_captured_at_utc']!=o['captured_at_utc'] or f['league'] not in sources:continue
        queries[f['league']].append((o,g))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        batches=list(pool.map(lambda l:source(l,sources[l],queries[l]),sorted(queries)))
    train=sorted([(d,x,y,v['league']) for v in batches for d,x,y in v['train']],key=lambda r:r[0]);targets=[r for v in batches for r in v['targets']]
    windows=collections.defaultdict(list)
    for t in targets:windows[week(t['capture'])].append(t)
    results=[];fitted={}
    for w,rr in sorted(windows.items()):
        tr=[r for r in train if r[0]<=asof(w)]
        if len(tr)<100:raise ValueError('training coverage')
        x=np.array([r[1] for r in tr]);y=np.array([r[2] for r in tr],int);league=[r[3] for r in tr]
        dc=fit(x,y,True);hf=hierarchical(x,y,league)
        train_lam=hf(x,league)
        xx=np.array([r['x'] for r in rr]);ll=[r['league'] for r in rr];lam=hf(xx,ll)
        shared=shared_fit(train_lam,y,False);shared_pace=shared_fit(train_lam,y,True);sk=skellam_fit(train_lam,y)
        covariance=common_component(lam,shared);cv2=common_component(lam,shared_pace);sh,sa=skellam_rates(lam,sk)
        p={'hier_independent':diff_probs(*lam.T),'hier_bivariate':diff_probs(lam[:,0]-covariance,lam[:,1]-covariance),
           'hier_bivariate_pace':diff_probs(lam[:,0]-cv2,lam[:,1]-cv2),'hier_skellam':diff_probs(sh,sa)}
        for i,r in enumerate(rr):
            results.append(dict(y=r['y'],date=r['date'],league=r['league'],p={'incumbent':r['p'],'joint_dc':forecast(r['x'],dc),**{k:v[i] for k,v in p.items()}}))
        fitted[w]=dict(n=len(rr),train=len(tr),shared_component_mean=float(covariance.mean()),pace_component_mean=float(cv2.mean()),skellam_coef=sk.tolist())
    if len(results)!=927 or len({r['league'] for r in results})!=38:raise ValueError(f'prior 927/38 cohort changed: {len(results)}')
    out=summarize(results)
    if abs(out['scores']['joint_dc']['ll']-1.0124648217018053)>1e-6:raise ValueError('prior DC comparator changed')
    competitive=[r for r in results if .5<=max(r['p']['incumbent'])<=.8]
    return dict(overall=out,competitive=summarize(competitive) if competitive else None,top5=summarize([r for r in results if r['league'] in TOP]),
                fitted=fitted,source_hashes={v['league']:v.get('source_sha256') for v in batches},historical_only=True,promotion_eligible=False,
                shared_marginal_intensities_fixed=True,skellam_fit_difference_only=True,league_partial_pooling=True,exact_prior_replay_guard=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    r=run(a.root);Path(a.out).write_text(json.dumps(r,indent=2));print('SOCCER_LEAGUE_DEPENDENCE',json.dumps({k:v for k,v in r.items() if k!='source_hashes'},sort_keys=True))
