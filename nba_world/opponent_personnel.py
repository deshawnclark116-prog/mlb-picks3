"""Independent opponent personnel/context ablation.

Learn historical team outcomes associated with player participation, shrunk
toward zero and adjusted for the opposing team's prior offensive baseline.
These are predictive associations, not individual causal defensive ratings.
All target-game features come from prior completed games and available roster
identities. No actual future matchups, assignments, or participants are used.
"""
import argparse,collections,datetime as dt,json
from pathlib import Path
import numpy as np
from nba_world.data import read,archives,teams,date,stamp,played,val,MARKETS,KEYS
from nba_world.distribution import RoleState,rows_for,own_target,RANGES
from nba_world.action_lab import Arm,evaluate
from nba_world.reconcile import load,reconcile
from nba_world.evaluate import mean,boot
FIELDS=("pts","reb","ast","tpm","fga","tpa","fta","tov","oreb")
P_FIELDS=("min","pts","reb","ast","fga","tpa","fta","stl","blk","pf","dreb","tov")
SCALE=np.asarray([115.,45.,27.,13.,90.,40.,25.,14.,11.])
TRAIN_END="2025-02-01";CAL_END="2025-04-15";TEST_START="2025-10-22";TEST_END="2026-04-15"
def offense(ps):
    return np.array([sum(val(p,k) for p in ps.values()) for k in FIELDS])/SCALE
class Personnel:
    def __init__(self):
        self.off=collections.defaultdict(list)
        self.impact=collections.defaultdict(list)
        self.team_resid=collections.defaultdict(list)
        self.audit=collections.Counter()
    def add(self,g):
        ts=teams(g);rows={t:played(g,t) for t in ts};actual={t:offense(rows[t]) for t in ts}
        # Remove expected opposing offensive level from final team outcome;
        # do not treat a player's minutes-weighted association as a causal
        # individual matchup measure.
        for t,opp in ((ts[0],ts[1]),(ts[1],ts[0])):
            baseline=self.off[opp][-20:]
            if len(baseline)>=5:
                residual=actual[opp]-np.mean(baseline,axis=0)
                residual=np.clip(residual,-1.,1.)
                self.team_resid[t].append(residual)
                for pid,p in rows[t].items():
                    w=min(1.,val(p,"min")/48.)
                    self.impact[(t,pid)].append((w,residual))
                self.audit["team_residuals"]+=1
            else:self.audit["warmup_team_games"]+=1
        for t in ts:self.off[t].append(actual[t])
    def context(self,h,t,roster):
        pool=set(roster);history=h.teams[t][-15:]
        minutes={p:sum(val(ps[p],"min") for _,ps,_ in history if p in ps)/max(1,len(history)) for p in pool}
        usual=collections.Counter()
        for _,ps,_ in history:
            for p,r in ps.items():usual[p]+=val(r,"min")/max(1,len(history))
        absent=sum(v for p,v in usual.items() if p not in pool)
        # Historical expected minutes are explicit soft weights, not a
        # claim of confirmed active status or a simulated rotation.
        weights=np.array([max(.1,minutes[p]) for p in sorted(pool)])
        weights/=max(1e-9,weights.sum())
        profiles=[];assoc=[];support=[]
        for pid in sorted(pool):
            prev=h.players.get(pid,[])[-20:]
            ps=np.array([[val(p,k) for k in P_FIELDS] for _,p in prev])
            if len(ps):
                exp=np.mean(ps,axis=0);per36=ps[:,1:].sum(axis=0)/max(1.,ps[:,0].sum())*36
                profiles.append(np.r_[exp,per36])
            else:profiles.append(np.zeros(len(P_FIELDS)*2-1))
            hist=self.impact[(t,pid)][-40:]
            sw=sum(w for w,_ in hist)
            # 8 effective full-game equivalents of zero-centered shrinkage.
            assoc.append(sum((w*r for w,r in hist),np.zeros(len(FIELDS)))/(sw+8.))
            support.append(sw)
        if not profiles:return np.zeros(2*(len(P_FIELDS)*2-1)+2*len(FIELDS)+6)
        p=np.stack(profiles);a=np.stack(assoc);s=np.array(support)
        old=np.mean(self.team_resid[t][-15:],axis=0) if self.team_resid[t] else np.zeros(len(FIELDS))
        return np.r_[weights@p,np.max(p,axis=0),weights@a,weights@a-old,
            absent,sum(minutes.values()),len(pool),weights@s,float(np.sum(weights[s>=3])),float(np.max(weights))]
def make(g,h,personnel,rosters):
    raw=rows_for(g,h,rosters);ts=teams(g)
    ctx={t:personnel.context(h,t,rosters[t]) for t in ts}
    owner={p:t for t,ps in rosters.items() for p in ps}
    # Separate opponent personnel from own-team roster effects. Baseline
    # already has own roster context and aggregate opponent profile.
    return {p:(np.r_[f,ctx[ts[1-ts.index(owner[p])]]].astype(np.float32),len(f),a,y,mn)
        for p,(f,a,y,mn) in raw.items()}
def build(games,ar=None):
    h=RoleState();p=Personnel();i=0;out=[];cov=collections.Counter();conf=[];corr=0;ledger=load()
    it=ar if ar is not None else [(g,None,None) for g in games if "2023-11-01"<=date(g).isoformat()<TEST_END]
    for g,orig,gr in it:
        d=date(g);ds=d.isoformat();gid=str(g["game_id"])
        cutoff=(stamp(orig["forecast_at_utc"]).date() if orig else d)-dt.timedelta(days=1)
        while i<len(games) and date(games[i])<cutoff:
            p.add(games[i]);h.add(games[i]);i+=1
        if not orig and CAL_END<=ds<TEST_START:continue
        ts=teams(g)
        if orig:
            roster={t:[] for t in ts}
            for r in orig["rows"]:
                t=str(r.get("team_id"));pid=str(r["player_id"])
                if t in roster and r.get("reported_status")!="OUT" and pid not in roster[t]:roster[t].append(pid)
        else:roster={t:h.roster(t) for t in ts}
        if any(len(v)<5 for v in roster.values()):cov["insufficient_rosters"]+=1;continue
        cov["games"]+=1
        raw=make(g,h,p,roster);records={}
        for pid,(f,k,a,y,mn) in raw.items():
            prior=h.players.get(pid,[])[-10:]
            emp=np.mean([[val(x,v) for v in KEYS] for _,x in prior],axis=0) if prior else np.zeros(4)
            records[pid]={"f":f,"k":k,"active":a,"y":y,"minutes":mn,"date":ds,"pid":pid,"game":gid,
                           "emp":emp,"hist_n":len(prior)}
        if not gr:out.extend(records.values());continue
        for r in gr["rows"]:
            pid=str(r["player_id"]);m=r["market"]
            if m not in MARKETS or pid not in records:continue
            x=records[pid];j=MARKETS.index(m)
            ok,y,c=reconcile(ledger,gid,pid,m,float(x["y"][j]),r.get("actual"),x["active"],bool(r["played"]))
            corr+=int(c)
            if not ok:conf.append([gid,pid,m]);continue
            out.append({**x,"market":m,"y":y,"base":float(r["projection"]),"base_active":float(r["p_active"]),
                "base_minutes":r.get("minutes_forecast"),"rank":r.get("frontend_rank"),
                "target":r.get("whole_projection"),"cp":r.get("reach_probability")})
    return out,dict(cov),dict(p.audit),conf,corr
def season_metrics(rows,arms):
    a=np.array([r["active"] for r in rows]);y=np.stack([r["y"] for r in rows])
    pred={k:v.predict(rows) for k,v in arms.items()};out={};rankrows=[]
    for j,m in enumerate(MARKETS):
        ks=np.array(list(RANGES[j]));truth=(y[:,j,None]>=ks)&a[:,None]
        targets=np.array([own_target(r["emp"][j]) for r in rows])
        eligible=(targets>= (6,3,2,1)[j])&(targets<=len(ks))&np.array([r["hist_n"]>=5 for r in rows])
        ids=np.where(eligible)[0];z={};ae={};bs={};fs={}
        for k,arm in arms.items():
            pa,mn,mu=pred[k];res=arm.res[j]
            v=(ks[None,:]-.5-mu[:,j,None])/np.sqrt(1+mu[:,j,None])
            q=(len(res)-np.searchsorted(res,v,side="left")+1)/(len(res)+2)
            q*=pa[:,None];ae[k]=abs(mu[:,j]-y[:,j]);bs[k]=np.mean((q-truth)**2,axis=1)
            fs[k]=(q[ids,targets[ids]-1]-truth[ids,targets[ids]-1])**2;z[k]=q
        for idx in ids:
            k=targets[idx]-1
            rankrows.append({"game":rows[idx]["game"],"pid":rows[idx]["pid"],"market":m,
              "hit":int(truth[idx,k]),"p":{name:float(q[idx,k]) for name,q in z.items()}})
        out[m]={"n":len(rows),"played":int(a.sum()),"fixed_n":len(ids),
          "mae":{k:float(np.mean(v[a])) for k,v in ae.items()},
          "grid_brier":{k:float(np.mean(v)) for k,v in bs.items()},
          "fixed_brier":{k:float(np.mean(v)) for k,v in fs.items()},
          "personnel_mae_gain_ci":boot([(rows[i]["game"],float(ae["box"][i]-ae["actions"][i])) for i in np.where(a)[0]]),
          "personnel_grid_gain_ci":boot([(r["game"],float(bs["box"][i]-bs["actions"][i])) for i,r in enumerate(rows)]),
          "personnel_fixed_gain_ci":boot([(rows[i]["game"],float(fs["box"][n]-fs["actions"][n])) for n,i in enumerate(ids)])}
    by=collections.defaultdict(list)
    for r in rankrows:by[r["game"]].append(r)
    top={}
    for n in (4,10):
        top[n]={}
        for k in arms:
            z=[r for rr in by.values() for r in sorted(rr,key=lambda r:(-r["p"][k],r["pid"],r["market"]))[:n]]
            top[n][k]={"n":len(z),"hits":sum(r["hit"] for r in z),"rate":mean([r["hit"] for r in z]),
                       "mean_probability":mean([r["p"][k] for r in z])}
    return {"markets":out,"top":top}
def intervention_check(g,h,p,rosters,removed):
    # Numerical check only: the opposing team's feature vector must
    # actually change when a known opposing player is removed.
    t=next(t for t in rosters if removed in rosters[t])
    opp=next(x for x in rosters if x!=t)
    r2={k:[v for v in ps if v!=removed] for k,ps in rosters.items()}
    a=make(g,h,p,rosters);b=make(g,h,p,r2)
    return bool(any(not np.allclose(a[x][0],b[x][0],equal_nan=True) for x in rosters[opp]))
def main():
    p=argparse.ArgumentParser();p.add_argument("--games",action="append",required=True)
    p.add_argument("--archive",required=True);p.add_argument("--grades",required=True);p.add_argument("--out",required=True);a=p.parse_args()
    games=read(a.games);rows,c,source,_,_=build(games)
    tr=[r for r in rows if r["date"]<TRAIN_END];ca=[r for r in rows if TRAIN_END<=r["date"]<CAL_END];te=[r for r in rows if r["date"]>=TEST_START]
    if len(tr)<20000 or len(ca)<1000 or len(te)<20000:raise ValueError("incomplete split")
    print("PERSONNEL_TRAIN",len(tr),"CAL",len(ca),"TEST",len(te),flush=True)
    arms={k:Arm(tr,ca,b) for k,b in (("box",False),("actions",True))}
    season=season_metrics(te,arms)
    ar,skip=archives(games,a.archive,a.grades,"2026-11-01");live,lc,ls,conf,corr=build(games,ar)
    result={"schema":"NBA_WORLD_OPPONENT_PERSONNEL_V1","production_changed":False,"promotion_allowed":False,
        "train_rows":len(tr),"cal_rows":len(ca),"season_rows":len(te),"season_games":len({r["game"] for r in te}),
        "season":season,"november":evaluate(live,arms),"source_audit":source,"archive_source_audit":ls,
        "coverage":c,"archive_coverage":lc,"conflicts":conf,"verified_corrections":corr,"skips":skip,
        "head_labels":{"box":"same baseline","actions":"opponent-personnel features"},
        "limits":["associations not causal individual defense","historical roster proxy not verified pretip lineup",
          "both test periods examined elsewhere in research","no new tracking or confirmed defender assignments","no promotion"]}
    Path(a.out).write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2),flush=True)
if __name__=="__main__":main()
