"""Independent predicted starting-five conditional experiment.

No target-game starting labels in forecasts. The first-stage starter model
is trained on earlier seasons, and fixed before the second-stage conditional
model's training. Historical oracle labels are evaluated only as a diagnostic.
Predicted five are never called confirmed.
"""
import argparse,collections,datetime as dt,json
from pathlib import Path
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from nba_world.data import read,archives,teams,date,stamp,played,val,MARKETS
from nba_world.distribution import RoleState,rows_for
from nba_world.lineup_lab import five_from_box,lineup_features
from nba_world.action_lab import Arm,evaluate
from nba_world.reconcile import load,reconcile
def choose_five(ids,prob):
    if len(ids)<5:return set()
    return set(sorted(ids,key=lambda p:(-prob[p],p))[:5])
def starter_training(games):
    h=RoleState();i=0;xs=[];ys=[]
    for g in games:
        d=date(g);ds=d.isoformat()
        if ds>="2025-07-01":break
        cutoff=d-dt.timedelta(days=1)
        while i<len(games) and date(games[i])<cutoff:h.add(games[i]);i+=1
        if ds<"2022-12-01":continue
        ts=teams(g);roster={t:h.roster(t) for t in ts}
        if any(len(v)<5 for v in roster.values()):continue
        y=five_from_box(g);owner={p:t for t,ps in roster.items() for p in ps}
        for p,(f,_,_,_) in rows_for(g,h,roster).items():
            xs.append(f);ys.append(p in y[owner[p]])
    if len(xs)<30000:raise ValueError("need older seasons for independent stage one")
    model=HistGradientBoostingClassifier(max_iter=150,max_leaf_nodes=23,min_samples_leaf=40,
         l2_regularization=5,learning_rate=.07,random_state=1337).fit(np.stack(xs),ys)
    return model,len(xs)
def build(games,starter,ar=None):
    h=RoleState();i=0;out=[];coverage=collections.Counter();ledger=load();conf=[];corr=0
    it=ar if ar is not None else [(g,None,None) for g in games if "2025-11-15"<=date(g).isoformat()<"2026-04-15"]
    for g,a,gr in it:
        d=date(g);gid=str(g["game_id"])
        cutoff=(stamp(a["forecast_at_utc"]).date() if a else d)-dt.timedelta(days=1)
        while i<len(games) and date(games[i])<cutoff:h.add(games[i]);i+=1
        ts=teams(g)
        if a:
            roster={t:[] for t in ts}
            for r in a["rows"]:
                t=str(r.get("team_id"));p=str(r["player_id"])
                if t in roster and r.get("reported_status")!="OUT" and p not in roster[t]:roster[t].append(p)
        else:roster={t:h.roster(t) for t in ts}
        if any(len(v)<5 for v in roster.values()):coverage["skipped_roster"]+=1;continue
        owner={p:t for t,ps in roster.items() for p in ps};f=rows_for(g,h,roster)
        ids=list(f)
        raw=starter.predict_proba(np.stack([f[p][0] for p in ids]))[:,1]
        pstart=dict(zip(ids,raw));pred={t:choose_five(roster[t],pstart) for t in ts}
        # Outcome starting five is used solely for diagnostics, never features.
        actual=five_from_box(g)
        for t in ts:
            if len(actual[t])==5:
                coverage["starter_teams"]+=1;coverage["starter_slots"]+=5
                coverage["correct_slots"]+=len(pred[t]&actual[t])
                coverage["exact_fives"]+=int(pred[t]==actual[t])
                coverage["true_starters_in_candidate_pool"]+=len(actual[t]&set(roster[t]))
        r={}
        for pid,(x,active,y,mn) in f.items():
            t=owner[pid];extra=lineup_features(h,pid,t,ts[1-ts.index(t)],pred)
            # The model sees estimated lineup, individual probability and
            # uncertainty among each team's marginal starting probabilities.
            q=np.array([pstart[z] for z in roster[t]])
            ent=float(np.sum(-q*np.log(np.clip(q,1e-8,1))-(1-q)*np.log(np.clip(1-q,1e-8,1))))
            r[pid]={"f":np.r_[x,extra,pstart[pid],ent],"k":len(x),"active":active,"y":y,"minutes":mn,"date":d.isoformat()}
        if not gr:out.extend(r.values());continue
        for row in gr["rows"]:
            pid=str(row["player_id"]);m=row["market"]
            if m not in MARKETS or pid not in r:continue
            x=r[pid];j=MARKETS.index(m);y=float(x["y"][j])
            ok,y,c=reconcile(ledger,gid,pid,m,y,row.get("actual"),x["active"],bool(row["played"]))
            corr+=int(c)
            if not ok:conf.append([gid,pid,m]);continue
            out.append({**x,"y":y,"game":gid,"pid":pid,"market":m,"base":float(row["projection"]),
                "base_active":float(row["p_active"]),"base_minutes":row.get("minutes_forecast"),
                "rank":row.get("frontend_rank"),"target":row.get("whole_projection"),"cp":row.get("reach_probability")})
    return out,dict(coverage),conf,corr
def main():
    p=argparse.ArgumentParser();p.add_argument("--games",action="append",required=True)
    p.add_argument("--archive",required=True);p.add_argument("--grades",required=True);p.add_argument("--out",required=True);a=p.parse_args()
    games=read(a.games);starter,n=starter_training(games)
    print("STARTER_TRAIN_ROWS",n,flush=True)
    rows,c,_,_=build(games,starter)
    tr=[r for r in rows if r["date"]<"2026-03-01"];ca=[r for r in rows if r["date"]>="2026-03-01"]
    if len(tr)<5000 or len(ca)<1000:raise ValueError("insufficient second-stage history")
    arms={n:Arm(tr,ca,flag) for n,flag in (("box",False),("actions",True))}
    ar,skip=archives(games,a.archive,a.grades,"2026-11-01")
    live,lc,conf,corr=build(games,starter,ar)
    result={"schema":"NBA_WORLD_PREDICTED_LINEUP_V1","promotion_allowed":False,"production_changed":False,
        "starter_training_rows":n,"second_stage_train_rows":len(tr),"calibration_rows":len(ca),
        "training_starter_accuracy_counts":c,"test_starter_accuracy_counts":lc,
        "verified_corrections":corr,"conflicts":conf,"metrics":evaluate(live,arms),"skips":skip,
        "head_labels":{"box":"unconditioned","actions":"predicted-lineup-conditioned"},
        "limitations":["predicted lineups are not confirmed lineups","starter model frozen before second-stage training",
            "same November retrospective cohort, no promotion","historical candidate rosters incomplete",
            "expanded older history also available to both arms; compare within-run box baseline"]}
    Path(a.out).write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2),flush=True)
if __name__=="__main__":main()
