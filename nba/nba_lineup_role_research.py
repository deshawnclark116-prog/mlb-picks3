"""Role-conditioned shot share adjustment using only prior dated box scores.
No direct tracking or defensive assignment claims. Learns relative rate
multipliers conditional on realized historical teammate participation.
"""
import collections,datetime as dt
import numpy as np
from sklearn.linear_model import PoissonRegressor

class RoleHistory:
    def __init__(self,games):
        self.games=sorted(games,key=lambda g:(str(g["date"])[:10],str(g["game_id"])))
        self.at=0;self.team=collections.defaultdict(list);self.player=collections.defaultdict(list)
        self.x=[];self.y=[];self.w=[];self.models=None
    def profile(self,tid,pids,active):
        """Expected contributor load from previous ten team games, not today's box."""
        active=np.asarray(active,bool);recent=self.team[tid][-10:]
        totals=collections.defaultdict(lambda:np.zeros(3))
        for roster in recent:
            for pid,v in roster.items():totals[pid]+=v
        creator=sum(v[1] for v in totals.values());spacer=sum(v[2] for v in totals.values())
        a=np.array([totals[pid][1]/max(creator,1.) for pid in pids])
        b=np.array([totals[pid][2]/max(spacer,1.) for pid in pids])
        mc=np.clip(1-active@a,0,1) if creator else np.zeros(len(active))
        ms=np.clip(1-active@b,0,1) if spacer else np.zeros(len(active))
        c=np.array([min(3.,totals[pid][1]/max(totals[pid][0],1.)/.12) for pid in pids])
        s=np.array([min(3.,totals[pid][2]/max(totals[pid][0],1.)/.15) for pid in pids])
        return np.stack(np.broadcast_arrays(mc[:,None],ms[:,None],mc[:,None]*c,mc[:,None]*s,ms[:,None]*c,ms[:,None]*s),axis=-1)
    def baseline(self,tid,pid):
        h=self.player[(tid,pid)][-18:];den=60.;num=np.array([.23,.15,.10])*60
        for i,(m,att) in enumerate(h):
            w=.91**(len(h)-1-i);den+=w*m;num+=w*att
        return num/den
    def advance(self,stamp,train=False):
        cutoff=stamp.date()-dt.timedelta(days=2)
        while self.at<len(self.games) and dt.date.fromisoformat(str(self.games[self.at]["date"])[:10])<=cutoff:
            g=self.games[self.at];self.at+=1
            for side in ("home","away"):
                tid=str(g[side]["id"]);ps=[p for p in g["players"] if p["side"]==side and float(p["min"])>0]
                if not ps:continue
                ids=[str(p["id"]) for p in ps];roster={}
                feat=self.profile(tid,ids,np.ones((1,len(ps)),bool))[0]
                for j,p in enumerate(ps):
                    pid=ids[j];m=float(p["min"]);a=np.array([float(p["fga"])-float(p["tpa"]),float(p["tpa"]),float(p["fta"])])
                    if not np.all(np.isfinite(a)) or np.any(a<0):raise ValueError("invalid historical attempts")
                    if train and len(self.team[tid])>=10:
                        expected=self.baseline(tid,pid)*m
                        self.x.append(feat[j]);self.y.append(a/expected);self.w.append(expected)
                    self.player[(tid,pid)].append((m,a));roster[pid]=np.array([m,float(p["ast"]),float(p["tpa"])])
                self.team[tid].append(roster)
    def freeze(self):
        if len(self.x)<1000:raise ValueError("insufficient prior role training")
        x=np.asarray(self.x);y=np.asarray(self.y);w=np.asarray(self.w);self.models=[]
        for i in range(3):
            model=PoissonRegressor(alpha=.03,fit_intercept=False,max_iter=300)
            model.fit(x,y[:,i],sample_weight=w[:,i]);self.models.append(model)
        return {"training_rows":len(x),"coef":[m.coef_.tolist() for m in self.models]}
    def multipliers(self,tid,pids,active):
        if self.models is None:raise ValueError("role model not frozen")
        x=self.profile(tid,pids,active);shape=x.shape[:2];xx=x.reshape(-1,x.shape[-1])
        return np.stack([np.clip(m.predict(xx),.5,2.).reshape(shape) for m in self.models],axis=-1)
