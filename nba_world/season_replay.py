"""Chronological 2024-25 replay of independent distribution and box models.

The test season was available in other research, so this is a new evaluation
split, not an untouched global holdout. Both models are rebuilt with parameters
trained before 2024-02-01 and calibrated before 2024-04-15. No test labels
are used to fit, select or calibrate either arm. Both may update raw histories
with completed games strictly before their as-of cutoff.
"""
import argparse,collections,datetime as dt,json
from pathlib import Path
import numpy as np
from nba_world.data import read,teams,date,played,val,MARKETS,KEYS
from nba_world.distribution import RoleState,rows_for,build,fit,distribution,logit,RANGES,own_target
from nba_world.action_lab import Arm
from nba_world.evaluate import mean,boot
START="2024-10-22";END="2025-04-14";TRAIN_END="2024-02-01";CAL_END="2024-04-15"
MIN_TARGET=(6,3,2,1)
def boxrows(rows):
    return [{"f":r[0],"k":len(r[0]),"active":r[1],"y":r[2],"minutes":r[3]} for r in rows]
def empirical(h,pid,t,j):
    hist=h.players.get(pid,[])[-20:];ks=np.array(list(RANGES[j]))
    prior=np.array([val(p,KEYS[j]) for _,p in hist])
    if len(prior):
        # Fixed beta-smoothed empirical comparator; no test-season fitting.
        p=(np.sum(prior[:,None]>=ks[None,:],axis=0)+.5)/(len(prior)+1)
        mu=float(np.mean(prior[-10:]))
    else:p=np.zeros(len(ks));mu=0.
    th=h.teams[t][-12:]
    pa=(sum(pid in ps for _,ps,_ in th)+.5)/(len(th)+1)
    return mu,p,pa,len(hist)
def replay(games,fitd,box):
    av,ac,mins,models,reg,cal,_=fitd;h=RoleState();i=0;rows=[];coverage=collections.Counter()
    batch=[]
    def flush(batch):
        if not batch:return
        x=np.stack([r["f"] for r in batch]);pa=ac.predict_proba(logit(av.predict_proba(x)[:,1])[:,None])[:,1]
        direct=np.stack([m.predict(x) for m in reg],axis=1).clip(min=0)
        pm=mins.predict(x);ba,bm,bmu=box.predict(batch)
        for j,m in enumerate(MARKETS):
            ks=np.array(list(RANGES[j]));p=distribution(models[j],x,j)
            p=cal[j].predict_proba(logit(p.ravel())[:,None])[:,1].reshape(p.shape)
            res=box.res[j];z=(ks[None,:]-.5-bmu[:,j,None])/np.sqrt(1+bmu[:,j,None])
            bp=(len(res)-np.searchsorted(res,z,side="left")+1)/(len(res)+2)
            for n,r in enumerate(batch):
                em,ep,ea,hist_n=r["empirical"][j];y=float(r["y"][j]);active=r["active"]
                truth=(y>=ks)&active;target=own_target(em)
                grid={"empirical":ep*ea,"box":bp[n]*ba[n],"direct":p[n]*pa[n]}
                means={"empirical":em,"box":float(bmu[n,j]),"direct":float(direct[n,j])}
                a={"empirical":ea,"box":float(ba[n]),"direct":float(pa[n])}
                row={"game":r["game"],"market":m,"pid":r["pid"],"played":bool(active),
                    "actual":y,"target":target,"hist_n":hist_n,
                    "abs_error":{k:abs(v-y) for k,v in means.items()},
                    "grid_brier":{k:float(np.mean((v-truth)**2)) for k,v in grid.items()},
                    "conditional_grid_brier":{k:float(np.mean((v-(y>=ks))**2)) for k,v in
                        (("empirical",ep),("box",bp[n]),("direct",p[n]))},
                    "active_brier":{k:(v-int(active))**2 for k,v in a.items()},
                    "minutes_error":{"box":abs(float(bm[n])-r["minutes"]),"direct":abs(float(pm[n])-r["minutes"])}}
                if hist_n>=5 and MIN_TARGET[j]<=target<=len(ks) and ea>=.60:
                    row["hit"]=int(active and y>=target)
                    row["p"]={k:float(v[target-1]) for k,v in grid.items()}
                rows.append(row)
    for g in games:
        d=date(g);ds=d.isoformat()
        if ds>=END:break
        cutoff=d-dt.timedelta(days=1)
        while i<len(games) and date(games[i])<cutoff:h.add(games[i]);i+=1
        if ds<START:continue
        ts=teams(g);roster={t:h.roster(t) for t in ts}
        if any(len(v)<5 for v in roster.values()):coverage["insufficient_roster"]+=1;continue
        coverage["games"]+=1
        owner={p:t for t,ps in roster.items() for p in ps}
        for t in ts:
            actual=played(g,t)
            coverage["actual_players"]+=len(actual)
            coverage["covered_actual_players"]+=len(set(actual)&set(roster[t]))
        for pid,(f,active,y,mn) in rows_for(g,h,roster).items():
            t=owner[pid]
            batch.append({"f":f,"game":str(g["game_id"]),"pid":pid,"active":active,"y":y,
                "minutes":mn,"empirical":[empirical(h,pid,t,j) for j in range(4)]})
        if len(batch)>=1000:flush(batch);batch=[]
        if coverage["games"]%200==0:print("SEASON_REPLAY_PROGRESS",dict(coverage),flush=True)
    flush(batch)
    return rows,dict(coverage)
def summarize(rows):
    arms=("empirical","box","direct");out={}
    for m in MARKETS:
        rr=[r for r in rows if r["market"]==m];pl=[r for r in rr if r["played"]];ft=[r for r in rr if "p" in r]
        out[m]={"n":len(rr),"played":len(pl),"fixed_target_n":len(ft),
             "mae":{k:mean([r["abs_error"][k] for r in pl]) for k in arms},
             "all_threshold_brier":{k:mean([r["grid_brier"][k] for r in rr]) for k in arms},
             "conditional_threshold_brier":{k:mean([r["conditional_grid_brier"][k] for r in pl]) for k in arms},
             "fixed_target_brier":{k:mean([(r["p"][k]-r["hit"])**2 for r in ft]) for k in arms},
             "direct_vs_box_mae_gain_ci":boot([(r["game"],r["abs_error"]["box"]-r["abs_error"]["direct"]) for r in pl]),
             "direct_vs_box_grid_gain_ci":boot([(r["game"],r["grid_brier"]["box"]-r["grid_brier"]["direct"]) for r in rr]),
             "direct_vs_box_fixed_gain_ci":boot([(r["game"],(r["p"]["box"]-r["hit"])**2-(r["p"]["direct"]-r["hit"])**2) for r in ft])}
    by=collections.defaultdict(list)
    for r in rows:
        if "p" in r:by[r["game"]].append(r)
    top={}
    for n in (4,10):
        top[n]={}
        for k in arms:
            picked=[r for rr in by.values() for r in sorted(rr,key=lambda r:(-r["p"][k],r["pid"],r["market"]))[:n]]
            top[n][k]={"n":len(picked),"hits":sum(r["hit"] for r in picked),"rate":mean([r["hit"] for r in picked]),
                "mean_probability":mean([r["p"][k] for r in picked]),
                "market_counts":dict(collections.Counter(r["market"] for r in picked))}
    pts=[r for r in rows if r["market"]=="points"];pl=[r for r in pts if r["played"]]
    return {"markets":out,"top_same_empirical_targets":top,
            "availability_brier":{k:mean([r["active_brier"][k] for r in pts]) for k in arms},
            "minutes_mae":{k:mean([r["minutes_error"][k] for r in pl]) for k in ("box","direct")}}
def main():
    p=argparse.ArgumentParser();p.add_argument("--games",action="append",required=True);p.add_argument("--out",required=True);a=p.parse_args()
    games=read(a.games)
    tr=build(games,"2022-11-01",TRAIN_END);ca=build(games,TRAIN_END,CAL_END)
    if len(tr)<30000 or len(ca)<1000:raise ValueError("insufficient prior-only data")
    print("SEASON_REPLAY_TRAIN",len(tr),len(ca),flush=True)
    fitd=fit(tr,ca);box=Arm(boxrows(tr),boxrows(ca),False)
    rows,coverage=replay(games,fitd,box)
    if coverage.get("games",0)<1100:raise ValueError("incomplete season replay")
    report={"schema":"NBA_WORLD_2024_25_REPLAY_V1","train_end_exclusive":TRAIN_END,"cal_end_exclusive":CAL_END,
            "test_start":START,"test_end_exclusive":END,"train_rows":len(tr),"cal_rows":len(ca),
            "rows":len(rows),"coverage":coverage,"metrics":summarize(rows),
            "limits":["2024-25 season previously used elsewhere for training; not a globally untouched holdout",
             "past-game roster proxy not game-specific pretip evidence","empirical targets not archived incumbent targets",
             "no current production comparator; no promotion","only regulation and overtime final box data available"]}
    Path(a.out).write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2),flush=True)
if __name__=="__main__":main()
