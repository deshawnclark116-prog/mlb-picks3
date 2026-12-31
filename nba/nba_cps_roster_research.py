"""Conditional Bernoulli roster distribution matching frozen marginals.
Exact cardinality conditioning, then calibrated finite scenario weights;
research only. No silent target repair when fewer than five players expected.
"""
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logsumexp

def count_distribution(q):
    p=np.array([1.])
    for a in q:p=np.convolve(p,[1-a,a])
    return p

def conditional_marginals(theta,required,fixed_size=False):
    q=expit(theta)
    u=count_distribution(q)
    z=u[required] if fixed_size else u[required:].sum()
    if z<=0:raise ValueError("impossible conditional roster partition")
    m=[]
    for i,a in enumerate(q):
        v=count_distribution(np.delete(q,i))
        b=required-1
        mass=(v[b] if 0<=b<len(v) else 0.) if fixed_size else v[max(0,b):].sum()
        m.append(a*mass/z)
    return np.asarray(m),float(np.logaddexp(0,theta).sum()+np.log(z))

def tilt_roster(target):
    p=np.asarray(target,float)
    if not np.all(np.isfinite(p)) or min(p)<0 or max(p)>1:raise ValueError("invalid marginal")
    forced=p==1;variable=(p>0)&(p<1);t=p[variable]
    need=max(0,5-int(forced.sum()))
    if t.sum()<need-1e-8:return None
    fixed=need>0 and abs(t.sum()-need)<1e-8
    if not need or not len(t):
        return {"q":p.copy(),"required":need,"fixed_size":fixed,"max_theoretical_drift":0.}
    if need>=len(t):return None
    theta=np.log(t/(1-t))
    def f(x):
        m,z=conditional_marginals(x,need,fixed)
        return z-x@t,m-t
    opt=minimize(f,theta,jac=True,method="L-BFGS-B",bounds=[(-35,35)]*len(t),
                 options={"ftol":1e-14,"gtol":1e-9,"maxiter":300})
    m,_=conditional_marginals(opt.x,need,fixed)
    drift=float(np.max(np.abs(m-t)))
    if drift>1e-5:return None
    q=p.copy();q[variable]=expit(opt.x)
    return {"q":q,"required":need,"fixed_size":fixed,"max_theoretical_drift":drift}

def sample_roster(target,seed,draws=2048):
    p=np.asarray(target,float);fit=tilt_roster(p)
    if fit is None:return None
    variable=(p>0)&(p<1);q=fit["q"][variable];fixed=fit["fixed_size"]
    rng=np.random.default_rng(seed);active=np.tile(p==1,(draws,1));needed=np.full(draws,fit["required"],int)
    # Sequential exact conditional sampling using suffix cardinality law.
    for ix,a in zip(np.flatnonzero(variable),range(len(q))):
        suffix=count_distribution(q[a+1:])
        def mass(k):
            if fixed:return np.array([suffix[i] if 0<=i<len(suffix) else 0 for i in k])
            return np.array([suffix[max(0,i):].sum() for i in k])
        yes=q[a]*mass(needed-1);no=(1-q[a])*mass(needed)
        if np.any(yes+no<=0):raise ValueError("empty conditional state")
        flag=rng.random(draws)<yes/(yes+no);active[:,ix]=flag;needed-=flag
    if np.any(active.sum(axis=1)<5):raise ValueError("invalid active roster")
    raw_drift=float(np.max(np.abs(active.mean(axis=0)-p)))
    # Calibrate scenario weights without changing scenarios. If finite support
    # cannot reproduce the marginals, report failure rather than force it.
    x=active[:,variable].astype(float);t=p[variable]
    if len(t):
        def objective(theta):
            z=x@theta;logz=logsumexp(z);w=np.exp(z-logz)
            return logz-theta@t,x.T@w-t
        opt=minimize(objective,np.zeros(len(t)),jac=True,method="L-BFGS-B",
            bounds=[(-35,35)]*len(t),options={"gtol":1e-8,"ftol":1e-13,"maxiter":300})
        z=x@opt.x;weights=np.exp(z-logsumexp(z))
    else:weights=np.ones(draws)/draws
    weighted_drift=float(np.max(np.abs(weights@active-p)))
    return {"active":active,"weights":weights,"raw_drift":raw_drift,
        "weighted_drift":weighted_drift,"max_theoretical_drift":fit["max_theoretical_drift"],
        "effective_sample_size":float(1/(weights@weights)),
        "passes_half_pp":weighted_drift<.005}

def replay(archive,grades):
    import gzip,json,collections
    from pathlib import Path
    from nba.nba_hierarchical_rotation_research import utc,EVAL_START
    from nba.nba_rotation_scenario_evidence import seed_for
    counts=collections.Counter();details=[]
    for path in sorted(Path(archive).glob("*.json.gz")):
        doc=json.loads(gzip.decompress(path.read_bytes()))
        for g in doc.get("games",[]):
            if utc(g["forecast_at_utc"])<EVAL_START or not (Path(grades)/(str(g["game_id"])+".json")).exists():continue
            if utc(g["forecast_at_utc"])>=utc(g["tipoff_utc"]):raise ValueError("post-tip archive")
            teams=collections.defaultdict(dict)
            for row in g["rows"]:
                if row.get("mean_basis")!="CONDITIONAL_ON_PLAYING":continue
                tid,pid=str(row["team_id"]),str(row["player_id"])
                p=float(row["p_active"])
                if pid in teams[tid] and teams[tid][pid]!=p:raise ValueError("marginal conflict")
                teams[tid][pid]=p
            for tid,ps in teams.items():
                counts["team_rosters"]+=1
                p=[ps[k] for k in sorted(ps)]
                r=sample_roster(p,seed_for(g["game_id"],tid))
                if r is None:
                    counts["infeasible_or_optimizer_failed"]+=1
                    details.append({"game":g["game_id"],"team":tid,"expected_active":sum(p),"status":"INFEASIBLE_OR_OPTIMIZER_FAILED"});continue
                counts["sampled"]+=1
                counts["passes_half_pp"]+=int(r["passes_half_pp"])
                details.append({"game":g["game_id"],"team":tid,"expected_active":sum(p),
                      **{k:v for k,v in r.items() if k not in ("active","weights")}})
    valid=[x for x in details if "weighted_drift" in x]
    return {"counts":dict(counts),"max_raw_drift":max(x["raw_drift"] for x in valid),
        "max_weighted_drift":max(x["weighted_drift"] for x in valid),"minimum_ess":min(x["effective_sample_size"] for x in valid),
        "median_ess":float(np.median([x["effective_sample_size"] for x in valid])),
        "max_theoretical_drift":max(x["max_theoretical_drift"] for x in valid),
        "failures":[x for x in details if not x.get("passes_half_pp")],
        "production_changed":False,"promotion_eligible":False,"details":details}
if __name__=="__main__":
    import argparse,json
    from pathlib import Path
    parser=argparse.ArgumentParser();parser.add_argument("--archive",required=True);parser.add_argument("--out",required=True)
    parser.add_argument("--grades",required=True)
    args=parser.parse_args();result=replay(args.archive,args.grades)
    Path(args.out).write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print("NBA_CPS_REAL_REPLAY",json.dumps({k:v for k,v in result.items() if k!="details"},sort_keys=True))
