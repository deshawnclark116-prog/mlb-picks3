"""Frozen-cohort 3PM diagnostic; no fitting to outcomes or promotion."""
import collections, math, random
import numpy as np
from scipy.special import logsumexp
from scipy.stats import betabinom
from sklearn.metrics import roc_auc_score
from nba.nba_rotation_scenario_evidence import calibrated_slope, crps_cdf

ARMS=("incumbent","challenger","analytic_opportunity","mean_tilt_hybrid")

def mixture_pmf(attempts,alpha,beta):
    n=np.asarray(attempts,dtype=int)
    if not len(n) or min(n)<0:raise ValueError("invalid conditional attempts")
    hist=np.bincount(n); support=np.arange(len(hist))
    weights=hist/sum(hist)
    pmf=np.zeros(len(hist))
    for k in np.flatnonzero(hist):
        pmf[:k+1]+=weights[k]*betabinom.pmf(support[:k+1],int(k),alpha,beta)
    return pmf/pmf.sum()

def tilt_mean(pmf,target):
    """Exponential tilt of exact attempt/BB count mixture, not a new fit.
    Retains log-PMF curvature; impossible target outside support fails closed.
    """
    p=np.asarray(pmf,float); k=np.arange(len(p)); valid=p>0
    if not valid.any() or not math.isfinite(target):return None
    low,high=k[valid][[0,-1]]
    if target<low-1e-10 or target>high+1e-10:return None
    if abs(target-low)<1e-10 or abs(target-high)<1e-10:
        out=np.zeros_like(p);out[low if abs(target-low)<1e-10 else high]=1;return out
    logp=np.log(p[valid]);x=k[valid]
    def calc(t):
        z=logp+t*x; q=np.exp(z-logsumexp(z));return float(q@x),q
    lo,hi=-1.,1.
    while calc(lo)[0]>target:lo*=2
    while calc(hi)[0]<target:hi*=2
    for _ in range(50):
        mid=(lo+hi)/2
        if calc(mid)[0]<target:lo=mid
        else:hi=mid
    out=np.zeros_like(p);out[valid]=calc((lo+hi)/2)[1]
    if abs(out@k-target)>1e-8:raise ValueError("hybrid mean mismatch")
    return out

def binned_murphy(p,y):
    p=np.asarray(p,float);y=np.asarray(y,float);base=float(y.mean())
    ids=np.minimum(9,(p*10).astype(int));rel=res=0.;bins=[];binned=np.empty_like(p)
    for i in range(10):
        mask=ids==i;n=int(mask.sum())
        if not n:continue
        q=float(p[mask].mean());r=float(y[mask].mean());w=n/len(p)
        rel+=w*(q-r)**2;res+=w*(r-base)**2;binned[mask]=q
        bins.append({"bin":i,"n":n,"mean_p":q,"observed":r})
    unc=base*(1-base);score=float(np.mean((p-y)**2))
    residual=score-(rel-res+unc)
    if abs(float(np.mean((binned-y)**2))-(rel-res+unc))>1e-10:raise ValueError("Murphy decomposition")
    clipped=np.clip(p,1e-6,1-1e-6)
    return {"brier":score,"REL":rel,"RES":res,"UNC":unc,"within_bin_residual":residual,
            "logloss":float(np.mean(-np.where(y==1,np.log(clipped),np.log1p(-clipped)))),
            "auc":float(roc_auc_score(y,p)),"calibration":calibrated_slope(p,y),"bins":bins}

def played_metrics(cdf,mean,actual):
    cdf=np.asarray(cdf,float); med=int(np.searchsorted(cdf,.5))
    return {"mean_abs_error":abs(mean-actual),"median_abs_error":abs(med-actual),
            "pinball_50":.5*abs(med-actual),"crps":crps_cdf(cdf,actual)}

def row_diagnostics(original,z,threshold,played,actual,old_p,new_p):
    p=z["three_pmf"];hy=tilt_mean(p,float(original["mean"]))
    samples=z["shooting_samples"];emp=np.bincount(samples)/len(samples)
    lat=(original.get("cdf_lattice") or {}).get("cdf")
    cdfs={"incumbent":np.asarray(lat,float) if lat else None,"challenger":np.cumsum(emp),
          "analytic_opportunity":np.cumsum(p),"mean_tilt_hybrid":np.cumsum(hy) if hy is not None else None}
    means={"incumbent":float(original["mean"]),"challenger":float(samples.mean()),
           "analytic_opportunity":float(p@np.arange(len(p))),"mean_tilt_hybrid":float(original["mean"])}
    probs={"incumbent":old_p,"challenger":new_p}
    if threshold is not None:
        for name,pmf in (("analytic_opportunity",p),("mean_tilt_hybrid",hy)):
            probs[name]=float(z["p_active"]*pmf[threshold:].sum()) if pmf is not None else None
    metrics={name:played_metrics(cdf,means[name],actual) for name,cdf in cdfs.items() if played and cdf is not None}
    return {"probabilities":probs,"played_metrics":metrics,"hybrid_feasible":hy is not None,
            "incumbent_lattice_mean_gap":abs(means["incumbent"]-sum(1-cdfs["incumbent"])) if cdfs["incumbent"] is not None else None}

def calibration_control(rows):
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import GroupKFold
    from scipy.special import logit
    y=np.asarray([r["hit"] for r in rows]);dates=np.asarray([r["date"] for r in rows])
    p={a:np.asarray([r["three_diag"]["probabilities"][a] for r in rows]) for a in ARMS}
    x=logit(np.clip(p["incumbent"],1e-6,1-1e-6)).reshape(-1,1)
    def fit(tr,te):
        return LogisticRegression(C=1e6,max_iter=1000).fit(x[tr],y[tr]).predict_proba(x[te])[:,1]
    cv=np.empty(len(y))
    for tr,te in GroupKFold(5).split(x,y,dates):cv[te]=fit(tr,te)
    p["v5_cal_group_cv"]=cv
    def summarize(m):
        return {a:binned_murphy(v[m],y[m]) for a,v in p.items()}
    allm=np.ones(len(y),bool)
    out={"grouped_cv_all_rows":summarize(allm),"by_threshold":{}}
    k=np.array([r["threshold"] for r in rows])
    for name,m in (("0.5",k==1),("1.5",k==2),("2.5plus",k>=3)):
        if m.any():out["by_threshold"][name]={"n":int(m.sum()),"actual_over":float(y[m].mean()),"mean_predicted":{a:float(v[m].mean()) for a,v in p.items()}}
    forward=np.full(len(y),np.nan)
    import datetime as dt
    for d in sorted(set(dates)):
        cutoff=(dt.date.fromisoformat(d)-dt.timedelta(days=2)).isoformat()
        tr=np.where(dates<=cutoff)[0];te=np.where(dates==d)[0]
        if len(tr)>=200 and len(set(y[tr]))==2:forward[te]=fit(tr,te)
    mask=np.isfinite(forward);p["v5_cal_forward"]=forward
    out["forward_n"]=int(mask.sum())
    if mask.any():out["forward_matched"]=summarize(mask)
    out["cv_not_prospective"]=True;out["forward_grade_availability_reconstructed"]=True
    return out

def summarize(rows):
    rows=[r for r in rows if r.get("three_diag") is not None]
    all_prob=[r for r in rows if r["threshold"] is not None]
    if len(all_prob)!=3055:raise ValueError("original 3PM threshold cohort changed")
    common=[r for r in all_prob if r["three_diag"]["hybrid_feasible"]]
    def metrics(rs,arms):
        y=[r["hit"] for r in rs];result={}
        for arm in arms:
            p=[r["three_diag"]["probabilities"][arm] for r in rs]
            result[arm]=binned_murphy(p,y)
        return result
    all_arms=metrics(all_prob,ARMS[:3]);common_arms=metrics(common,ARMS)
    def continuous(rs):
        rs=[r for r in rs if r["played"] and all(a in r["three_diag"]["played_metrics"] for a in ARMS)]
        return {"n":len(rs),"metrics":{a:{k:float(np.mean([r["three_diag"]["played_metrics"][a][k] for r in rs])) for k in ("mean_abs_error","median_abs_error","pinball_50","crps")} for a in ARMS}}
    def delta_ci(rs,a,b):
        blocks=collections.defaultdict(lambda:[0.,0])
        def ll(p,y):
            p=min(1-1e-6,max(1e-6,p));return -math.log(p if y else 1-p)
        for r in rs:
            p=r["three_diag"]["probabilities"];bl=blocks[r["date"]]
            bl[0]+=ll(p[a],r["hit"])-ll(p[b],r["hit"]);bl[1]+=1
        v=list(blocks.values());rng=random.Random(20261231);res=[]
        for _ in range(2000):
            draw=[v[rng.randrange(len(v))] for _ in v];res.append(sum(x[0] for x in draw)/sum(x[1] for x in draw))
        res.sort();return [res[49],res[1949]]
    return {"calibration_control":calibration_control(common),"full_threshold_n":len(all_prob),"hybrid_common_n":len(common),
        "hybrid_infeasible_threshold_n":len(all_prob)-len(common),"all_threshold_arms":all_arms,"common_threshold_arms":common_arms,
        "common_date_cluster_delta_95":{"hybrid_vs_incumbent":delta_ci(common,"mean_tilt_hybrid","incumbent"),
            "hybrid_vs_challenger":delta_ci(common,"mean_tilt_hybrid","challenger"),
            "analytic_vs_challenger":delta_ci(all_prob,"analytic_opportunity","challenger")},
        "played_on_threshold_cohort":continuous(common),"played_all_3pm":continuous(rows),
        "max_incumbent_lattice_mean_gap":max(r["three_diag"]["incumbent_lattice_mean_gap"] or 0 for r in rows),
        "bins":"fixed 10 equal-width; residual included for exact identity; REL and RES depend on bins",
        "hybrid":"exponential tilt of analytic conditional beta-binomial mixture to frozen V5 mean; not shape-invariant or prospective",
        "p_active":"same frozen marginal in all arms; no CPS correction"}
