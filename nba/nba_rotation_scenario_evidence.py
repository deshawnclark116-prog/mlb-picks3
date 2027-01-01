"""NBA structural scenario and dispersion research helpers. No production writes."""
from __future__ import annotations
import hashlib,math
import numpy as np
from scipy.special import betainc

DRAWS=256
def scenario_allocations(priors,probs,seed,draws=DRAWS):
    """Regulation-only first ablation, active roster sampled from frozen marginals.
    No correlations, game-script effects, or OT are invented. Invalid states
    (<5 active) are rejected, and acceptance / induced marginal drift reported.
    """
    w=np.asarray(priors,dtype=float);p=np.asarray(probs,dtype=float)
    if len(w)!=len(p) or np.any(~np.isfinite(w)) or np.any(w<=0) or np.any((p<0)|(p>1)):raise ValueError("invalid scenario inputs")
    rng=np.random.default_rng(seed)
    active=rng.random((draws,len(p)))<p
    valid=active.sum(axis=1)>=5
    active=active[valid]
    if not len(active):return None
    weights=active*w[None,:]
    caps=active*48.
    lo=np.zeros((len(active),1));hi=np.full((len(active),1),48./min(w))
    for _ in range(45):
        mid=(lo+hi)/2.
        undershoot=np.minimum(caps,weights*mid).sum(axis=1,keepdims=True)<240
        lo=np.where(undershoot,mid,lo);hi=np.where(undershoot,hi,mid)
    minutes=np.minimum(caps,weights*hi)
    if not np.allclose(minutes.sum(axis=1),240,atol=1e-7,rtol=0) or np.any(minutes[~active]!=0) or np.any(minutes>48+1e-8):
        raise ValueError("scenario budget failed")
    return {"minutes":minutes,"active":active,"accepted":int(valid.sum()),"requested":draws,
            "max_marginal_drift":float(np.max(np.abs(active.mean(axis=0)-p)))}

def seed_for(game,team):
    return int.from_bytes(hashlib.sha256((str(game)+"|"+str(team)+"|20261231").encode()).digest()[:8],"big")

def nb_cdf(means,shape,ks):
    means=np.asarray(means,dtype=float).reshape(-1,1)
    p=shape/(shape+means)
    return betainc(shape,np.asarray(ks,dtype=float).reshape(1,-1)+1.,p).mean(axis=0)

def mixture_probability(means,shape,threshold):
    if threshold<=0:return 1.
    return float(1.-nb_cdf(means,shape,[threshold-1])[0])

def crps_cdf(cdf,actual):
    y=int(actual)
    if y!=actual or y<0:raise ValueError("count outcome")
    n=max(len(cdf),y+1)
    v=np.ones(n);v[:len(cdf)]=cdf
    return float(np.sum((v-(np.arange(n)>=y))**2))

def count_crps(means,shape,actual):
    n=max(int(actual)+1,128)
    while True:
        c=nb_cdf(means,shape,np.arange(n))
        if c[-1]>=1-1e-8:break
        n*=2
        if n>2048:raise ValueError("count tail too large")
    return crps_cdf(c,actual)

def calibrated_slope(probs,hits):
    from sklearn.linear_model import LogisticRegression
    y=np.asarray(hits)
    if len(np.unique(y))<2:return None
    p=np.clip(probs,1e-6,1-1e-6)
    z=np.log(p/(1-p)).reshape(-1,1)
    model=LogisticRegression(C=1e6,solver="lbfgs",max_iter=1000).fit(z,y)
    return {"intercept":float(model.intercept_[0]),"slope":float(model.coef_[0,0])}
