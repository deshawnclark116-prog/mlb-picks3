"""Research-only Points scoring payload: explicit cap and exact native tails."""
from __future__ import annotations
from collections import Counter
import math
CAP=60
SCHEMA="NBA_POINTS_CONDITIONAL_EVAL_V1"
def _base(cdf,tail,kind):
    if len(cdf)!=CAP or any(not math.isfinite(p) or p<0 or p>1 for p in cdf) or any(a>b for a,b in zip(cdf,cdf[1:])) or abs(cdf[-1]+tail-1)>1e-10:
        raise ValueError("NBA_POINTS_INVALID_GRID")
    return {"schema":SCHEMA,"conditioning":"PLAYED","cap":CAP,"cdf_0_to_59":cdf,"p_ge_60":tail,"upper_tail_probability_gt_005":tail>.005,"kind":kind}
def empirical(samples):
    counts=Counter()
    for value in samples:
        x=int(value)
        if x<0 or x!=value:raise ValueError("NBA_POINTS_NONINTEGER_DRAW")
        counts[x]+=1
    n=sum(counts.values())
    if not n:raise ValueError("NBA_POINTS_NO_PLAYED_DRAWS")
    cum=0;grid=[]
    for k in range(CAP):
        cum+=counts[k];grid.append(cum/n)
    # Keep the uncensored finite empirical distribution including all upper tails.
    return {**_base(grid,(n-cum)/n,"EMPIRICAL_PLAYED_DRAWS"),"n_played_draws":n,
            "pmf_counts":[[k,counts[k]] for k in sorted(counts)]}
def parametric(mu,alpha):
    from scipy.stats import nbinom,poisson
    mu=max(float(mu),1e-6);alpha=float(alpha)
    if not math.isfinite(mu) or not math.isfinite(alpha):raise ValueError("NBA_POINTS_INVALID_NB")
    model=poisson(mu) if alpha<1e-6 else nbinom(1/alpha,(1/alpha)/(1/alpha+mu))
    grid=[float(model.cdf(k)) for k in range(CAP)]
    return {**_base(grid,1-grid[-1],"POISSON" if alpha<1e-6 else "NEGATIVE_BINOMIAL"),"mu":mu,"alpha":alpha}
def score(payload,y,tol=1e-9):
    if int(y)!=y or y<0:raise ValueError("NBA_POINTS_INVALID_OUTCOME")
    y=int(y)
    capped=sum((p-int(y<=k))**2 for k,p in enumerate(payload["cdf_0_to_59"]))
    if payload["kind"]=="EMPIRICAL_PLAYED_DRAWS":
        counts=dict(payload["pmf_counts"]);n=payload["n_played_draws"];cum=0;full=0.
        for k in range(max(max(counts),y)):
            cum+=counts.get(k,0);full+=(cum/n-int(y<=k))**2
        return {"crps_capped60":capped,"crps_full":full,"tail_error_upper_bound":0.0}
    from scipy.stats import poisson,nbinom
    mu=payload["mu"];alpha=payload["alpha"]
    if payload["kind"]=="POISSON":
        d=poisson(mu);shift=d
    elif payload["kind"]=="NEGATIVE_BINOMIAL":
        r=1/alpha;p=r/(r+mu);d=nbinom(r,p);shift=nbinom(r+1,p)
    else:raise ValueError("NBA_POINTS_UNSUPPORTED_KIND")
    # Beyond L>=y, sum S(k)^2 <= sum S(k)=E[(X-L)+].
    # For Poisson/NB, E[X*1(X>L)] = mu*P(shifted X>=L).
    # Use a still-conservative upper bound without subtracting L*S(L).
    L=max(60,y+1)
    bound=mu*float(shift.sf(L-1))
    while bound>tol and L<100_000:
        L*=2;bound=mu*float(shift.sf(L-1))
    if bound>tol:raise ValueError("NBA_POINTS_TAIL_UNRESOLVED")
    full=sum((float(d.cdf(k))-int(y<=k))**2 for k in range(L))
    return {"crps_capped60":capped,"crps_full":full,"tail_error_upper_bound":bound}
