"""Team-constrained shot opportunity and beta-binomial conversion research.

Uses only earlier dated completed box scores; no current final roster or
incumbent numeric stat forecast. Separate first shooting-volume ablation:
budget 2PA, 3PA, FTA jointly from team history, allocate per active scenario
by player-specific exposure. No claim of full possession accounting.
"""
from __future__ import annotations
import collections, datetime as dt, math
import numpy as np

RATE_PRIORS=np.array([.23,.15,.10])
CONVERSION_PRIORS=np.array([.53,.36,.78])
PSEUDO_MINUTES=60.
PSEUDO_ATTEMPTS=np.array([50.,35.,30.])
TEAM_PRIOR=np.array([54.,36.,22.])

class ShootingHistory:
    def __init__(self,games):
        self.games=sorted(games,key=lambda g:(str(g["date"])[:10],str(g["game_id"])))
        self.at=0;self.player=collections.defaultdict(list);self.team=collections.defaultdict(list)
    def advance(self,cutoff):
        # Date-only source: use matches at least two entire calendar days before snapshot date.
        last=cutoff.date()-dt.timedelta(days=2)
        while self.at<len(self.games) and dt.date.fromisoformat(str(self.games[self.at]["date"])[:10])<=last:
            g=self.games[self.at];self.at+=1
            for side in ("home","away"):
                tid=str(g[side]["id"]);players=[p for p in g["players"] if p["side"]==side]
                total=np.zeros(3);mins=0.
                for p in players:
                    m=float(p["min"])
                    at=np.array([float(p["fga"])-float(p["tpa"]),float(p["tpa"]),float(p["fta"])])
                    made=np.array([float(p["fgm"])-float(p["tpm"]),float(p["tpm"]),float(p["ftm"])])
                    if not (math.isfinite(m) and m>=0 and np.all(np.isfinite(at)) and np.all(np.isfinite(made)) and np.all(at>=0) and np.all(made>=0) and np.all(made<=at)):
                        raise ValueError("invalid dated box counts")
                    total+=at;mins+=m
                    if m>0:self.player[(tid,str(p["id"]))].append((m,at,made))
                # Do not learn budgets from obviously incomplete boxes.
                if mins>=235 and mins<=320:self.team[tid].append(total*240./mins)
    def player_params(self,team,pid):
        h=self.player[(team,pid)][-18:]
        n=PSEUDO_MINUTES;att=RATE_PRIORS*PSEUDO_MINUTES
        alpha=CONVERSION_PRIORS*PSEUDO_ATTEMPTS
        beta=(1-CONVERSION_PRIORS)*PSEUDO_ATTEMPTS
        for i,(m,a,b) in enumerate(h):
            w=.91**(len(h)-1-i);n+=w*m;att+=w*a
            alpha+=w*b;beta+=w*(a-b)
        return att/n,alpha,beta
    def budgets(self,team,rng,n):
        recent=self.team[team][-20:]
        if not recent:return np.tile(TEAM_PRIOR,(n,1)).astype(int)
        # Paired historical 2PA/3PA/FTA draws preserve their empirical covariance.
        obs=np.asarray(recent)
        idx=rng.integers(0,len(obs),size=n)
        shrunk=(len(obs)*obs[idx]+4*TEAM_PRIOR)/(len(obs)+4)
        return np.maximum(0,np.rint(shrunk)).astype(int)

def shooting_draws(minutes,budgets,params,seed,replicates=4,role_multipliers=None):
    rng=np.random.default_rng(seed)
    minutes=np.repeat(np.asarray(minutes,float),replicates,axis=0)
    budgets=np.repeat(np.asarray(budgets,int),replicates,axis=0)
    if role_multipliers is not None:
        role_multipliers=np.repeat(np.asarray(role_multipliers,float),replicates,axis=0)
        if role_multipliers.shape!=(*minutes.shape,3) or np.any(~np.isfinite(role_multipliers)) or np.any(role_multipliers<=0):raise ValueError("invalid role multipliers")
    k=minutes.shape[1]
    rates=np.stack([x[0] for x in params]);alpha=np.stack([x[1] for x in params]);beta=np.stack([x[2] for x in params])
    attempts=np.zeros((len(minutes),k,3),dtype=int)
    for d,(m,b) in enumerate(zip(minutes,budgets)):
        for j in range(3):
            weights=m*rates[:,j]
            if role_multipliers is not None:weights=weights*role_multipliers[d,:,j]
            if weights.sum()<=0:raise ValueError("no active shot exposure")
            attempts[d,:,j]=rng.multinomial(int(b[j]),weights/weights.sum())
    if not np.array_equal(attempts.sum(axis=1),budgets) or np.any(attempts[minutes==0]!=0):
        raise ValueError("team opportunity conservation")
    conversion=rng.beta(alpha[None,:,:],beta[None,:,:],size=attempts.shape)
    made=rng.binomial(attempts,conversion)
    points=2*made[:,:,0]+3*made[:,:,1]+made[:,:,2]
    return {"points":points,"three_pointers_made":made[:,:,1],"active":minutes>0,
            "attempts":attempts,"budgets":budgets,"alpha":alpha,"beta":beta}

def sample_crps(values,actual):
    x=np.sort(np.asarray(values,dtype=float));n=len(x)
    if not n:raise ValueError("empty empirical count distribution")
    return float(np.mean(np.abs(x-actual))-np.dot(2*np.arange(n)-n+1,x)/(n*n))
def sample_probability(values,threshold):
    x=np.asarray(values)
    # One observation of prior uncertainty, not a fitted tail adjustment.
    return float((np.sum(x>=threshold)+.5)/(len(x)+1))
