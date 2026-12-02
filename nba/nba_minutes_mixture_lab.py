#!/usr/bin/env python3
"""Independent NBA minutes-mixture reach model. No target reductions.
Fit historical played-game minutes quantiles conditional on starter role;
learn stat survival conditional on realized minutes and integrate out minutes
at prediction time. Test uses only originally archived starter evidence,
team identity, p_active, and original whole-number target. No sportsbook data.
"""
import argparse,collections,json
from pathlib import Path
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier,HistGradientBoostingRegressor
from nba.nba_raw_distribution_lab import (CUT,SCALES,MAX,dayof,features,update,raw_test_games)
from nba.nba_v4_backtest import load
from nba.nba_independent_no_hindsight_opportunity_lab import STATS
from nba.nba_top4_independent_audit import MARKETS,MINIMUM,score,bootstrap
QUANTILES=(.1,.3,.5,.7,.9)
PARAMS=dict(max_iter=100,max_leaf_nodes=15,min_samples_leaf=100,l2_regularization=12,learning_rate=.06,random_state=17)
def role_features(f,starter):
    return np.r_[f,float(starter)]
def minute_worlds(models,x):
    q=np.column_stack([m.predict(x) for m in models])
    return np.sort(np.clip(q,1,48),axis=1)
def integrate(model,x,minutes,k):
    n,w=minutes.shape
    z=np.c_[np.repeat(x,w,axis=0),minutes.reshape(-1),np.repeat(k,w)]
    return model.predict_proba(z)[:,1].reshape(n,w).mean(axis=1)
def self_test():
    class M:
        def predict_proba(self,x):
            p=np.clip((x[:,-2]-x[:,-1])/40,0,1)
            return np.c_[1-p,p]
    x=np.zeros((2,3));minutes=np.array([[10.,20.,30.],[20.,30.,40.]])
    assert np.allclose(integrate(M(),x,minutes,np.array([5,5])),[.375,.625])
    assert np.all(integrate(M(),x,minutes,np.array([10,10]))<integrate(M(),x,minutes,np.array([5,5])))
    print("PASS: marginalization over future minutes, exact threshold monotonicity")
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--root",default=".");ap.add_argument("--out",default="nba_minutes_mixture_report.json");ap.add_argument("--self-test",action="store_true");a=ap.parse_args()
    self_test()
    if a.self_test:return
    root=Path(a.root)
    raw=load([root/"nba/data/nba_v4_games_2025_26.jsonl.gz",root/"nba/data/nba_v4_games_2026_27.jsonl"])
    tests,coverage=raw_test_games(root)
    events=collections.defaultdict(list);queries=collections.defaultdict(list)
    for g in raw:events[dayof(g)].append(g)
    for g in tests:queries[g["asof"]].append(g)
    player=collections.defaultdict(list);teams=collections.defaultdict(list)
    train={m:([],[],[]) for m in MARKETS};mx=[];my=[]
    for day in sorted(set(events)|set(queries)):
        for g in queries[day]:
            for r in g["rows"]:
                own=r["team"];other=g["away"] if own==g["home"] else g["home"]
                if own not in (g["home"],g["away"]):raise ValueError("foreign team")
                side="home" if own==g["home"] else "away"
                f=features(player,teams,r["id"],own,other,day,side,r["market"])
                fm=features(player,teams,r["id"],own,other,day,side,"points")
                # Eligibility already requires archived confirmed/expected starter.
                r["x"]=role_features(f,True) if f is not None else None
                r["mx"]=role_features(fm,True) if fm is not None else None
        for g in events[day]:
            if day>=CUT:continue
            for p in g["players"]:
                if p["min"]<=0:continue
                own=str(p["team"]);side=p["side"];other=str(g["away" if side=="home" else "home"]["id"])
                for m in MARKETS:
                    f=features(player,teams,str(p["id"]),own,other,day,side,m)
                    if f is None:continue
                    z=role_features(f,p["start"])
                    if m=="points":mx.append(z);my.append(p["min"])
                    stat=STATS[m];prior=np.mean([x[stat] for x in player[str(p["id"])][-5:]])
                    center=round(prior);scale=SCALES[m]
                    ks={MINIMUM[m],*range(max(MINIMUM[m],center-2*scale),min(MAX[m],center+2*scale)+1,scale)}
                    x,y,conditional=train[m]
                    for k in sorted(ks):
                        x.append(np.r_[z,k]);conditional.append(np.r_[z,p["min"],k]);y.append(int(p[stat]>=k))
        for g in events[day]:update(g,day,player,teams)
    mx=np.asarray(mx);my=np.asarray(my)
    minute_models=[HistGradientBoostingRegressor(**PARAMS,loss="quantile",quantile=q).fit(mx,my) for q in QUANTILES]
    direct={};mix={}
    for m,(x,y,conditional) in train.items():
        x=np.asarray(x);y=np.asarray(y);conditional=np.asarray(conditional)
        direct[m]=HistGradientBoostingClassifier(**PARAMS,monotonic_cst=[0]*(x.shape[1]-1)+[-1]).fit(x,y)
        mix[m]=HistGradientBoostingClassifier(**PARAMS,monotonic_cst=[0]*(conditional.shape[1]-1)+[-1]).fit(conditional,y)
        print("MIX_TRAIN",m,len(y),flush=True)
    allrows=[r for g in tests for r in g["rows"]];known=[r for r in allrows if r["x"] is not None and r["mx"] is not None]
    for r in allrows:r["direct"]=r["mixture"]=r["p"]
    for m in MARKETS:
        rows=[r for r in known if r["market"]==m]
        if not rows:continue
        x=np.stack([r["x"] for r in rows]);ks=np.array([r["k"] for r in rows])
        mins=minute_worlds(minute_models,np.stack([r["mx"] for r in rows]))
        direct_q=direct[m].predict_proba(np.c_[x,ks])[:,1]
        mixture_q=integrate(mix[m],x,mins,ks)
        for r,d,q,mm in zip(rows,direct_q,mixture_q,mins):
            r["direct"]=float(d*r["pactive"]);r["mixture"]=float(q*r["pactive"])
            r["minute_median"]=float(mm[2]);r["minute_low"]=float(mm[0]);r["minute_high"]=float(mm[-1])
    for r in allrows:r["fixed_blend"]=(r["mixture"]+r["p"])/2
    # minutes are a player-level metric, not repeated per market.
    unique={}
    for g in tests:
        for r in g["rows"]:
            if "minute_median" in r and r["played"] and np.isfinite(r["minutes_actual"]) and np.isfinite(r["minutes"]):unique[(g["id"],r["id"])]=r
    mm=list(unique.values())
    out={"status":"RECONSTRUCTED_DIAGNOSTIC_ONLY","promotion_allowed":False,"coverage":{"known":len(known),"total":len(allrows),**coverage},
         "minutes":{"n":len(mm),"incumbent_mae":float(np.mean([abs(r["minutes"]-r["minutes_actual"]) for r in mm])),
                    "mixture_median_mae":float(np.mean([abs(r["minute_median"]-r["minutes_actual"]) for r in mm])),
                    "interval80_coverage":float(np.mean([r["minute_low"]<=r["minutes_actual"]<=r["minute_high"] for r in mm]))},
         "results":{}}
    for k in ("direct","mixture","fixed_blend"):
        pairs=[]
        for g in tests:
            rows=g["rows"];new=sorted(rows,key=lambda r:(-r[k],-r["pactive"],r["player"].casefold(),MARKETS.index(r["market"])))[:4]
            pairs.append({"day":g["day"],"old":rows[:4],"new":new})
        old=[r for g in pairs for r in g["old"]];new=[r for g in pairs for r in g["new"]]
        out["results"][k]={"games":len(pairs),"old_top4":score(old),"new_top4":score(new,k),
            "same_all_baseline":score(allrows),"same_all_candidate":score(allrows,k),
            "same_old_card_candidate":score(old,k),"delta_hit_rate_ci95":bootstrap(pairs),
            "market_top4":{m:score([r for r in new if r["market"]==m],k) for m in MARKETS}}
    Path(a.out).write_text(json.dumps(out,indent=2));print("MIXTURE_RESULT",json.dumps(out),flush=True)
if __name__=="__main__":main()
