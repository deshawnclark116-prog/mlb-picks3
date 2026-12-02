#!/usr/bin/env python3
"""Independent raw NBA stat distribution head, compared at V5 frozen targets.
Train entirely before October 2026; forecast from dated prior player/team
boxes, no final roster inference and no sportsbook data. V5 supplies only
the pretip player universe, active probability and original target.
Historical reconstruction, not a live promotion test.
"""
import argparse,collections,json,datetime as dt
from pathlib import Path
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from nba.nba_v4_backtest import load
from nba.nba_independent_no_hindsight_opportunity_lab import make_features,STATS
from nba.nba_top4_independent_audit import (select,read,stamp,ET,MARKETS,MINIMUM,score,bootstrap)
CUT=dt.date(2026,10,1)
SCALES={"points":4,"rebounds":2,"assists":1,"three_pointers_made":1}
MAX={"points":55,"rebounds":24,"assists":20,"three_pointers_made":12}
def dayof(g):return stamp(g["date"]).astimezone(ET).date()
def features(player,teams,pid,own,opp,day,side,market):
    h=player[pid];stat=STATS[market]
    f=make_features(h,teams[own],teams[opp],day,side,stat)
    if f is None:return None
    last=h[-15:]
    mins=np.array([x["min"] for x in last],float)
    a=np.array([x[stat] for x in last],float)
    att=np.array([x["tpa"] for x in last],float)
    n=len(last)
    # Additional opportunity profile from prior dates only.
    return np.r_[f["features"],np.mean(a[-3:]),np.std(a),np.quantile(a,.25),
        np.quantile(a,.75),np.std(mins),np.mean(mins[-3:])-np.mean(mins),
        np.mean(att),np.std(att),np.mean([x["start"] for x in last]),
        np.sum([x["tpm"] for x in last])/(max(1.,att.sum())),
        n]
def update(g,day,player,teams):
    for side,other in (("home","away"),("away","home")):
        own=str(g[side]["id"]);ps=[p for p in g["players"] if p["side"]==side]
        op=[p for p in g["players"] if p["side"]==other]
        poss=max(60.,sum(p["fga"]+.44*p["fta"]-p["oreb"]+p["tov"] for p in ps))
        v={"poss":poss}
        for stat in STATS.values():v[stat+"_allowed"]=sum(p[stat] for p in op)
        teams[own].append(v)
    for p in g["players"]:
        if p["min"]>0:
            player[str(p["id"])].append({**p,"date":day.isoformat()})
def raw_test_games(root):
    games=[];coverage=collections.Counter()
    for f in sorted((root/"docs/nba_v5_archive/last").glob("*.json*")):
        for g in read(f).get("games",[]):
            gid=str(g["game_id"]);p=root/"docs/nba_v5_grades/last"/(gid+".json")
            if not p.exists():continue
            grade=read(p)
            if g["forecast_at_utc"]!=grade.get("forecast_at_utc") or stamp(g["forecast_at_utc"])>=stamp(g["tipoff_utc"]):continue
            rows=select(g,grade)
            if len(rows)<4:continue
            mapping={(str(r["player_id"]),r["market"]):str(r["team_id"]) for r in g["rows"]}
            home=str(g.get("home_id") or "");away=str(g.get("away_id") or "")
            # The venue must come from original game data, never final lineup.
            if not home or not away:
                coverage["missing_archive_team_ids"]+=1;continue
            for r in rows:r["team"]=mapping[(r["id"],r["market"])]
            games.append({"id":gid,"day":stamp(g["tipoff_utc"]).astimezone(ET).date().isoformat(),
                "asof":stamp(g["forecast_at_utc"]).astimezone(ET).date(),
                "home":home,"away":away,"rows":rows})
    return games,dict(coverage)
def self_test():
    p=collections.defaultdict(list);t=collections.defaultdict(list)
    date=dt.date(2026,1,10)
    for i in range(5):
        p["1"].append({"date":"2026-01-01","min":30,"start":True,"pts":15,"reb":5,"ast":4,"tpm":1,"fga":10,"tpa":3,"fta":2})
    for team in ("2","3"):t[team]=[{"poss":100,"pts_allowed":110,"reb_allowed":45,"ast_allowed":25,"tpm_allowed":12}]*5
    f=features(p,t,"1","2","3",date,"home","points")
    assert f is not None and np.isfinite(f).all()
    p["1"][-1]["date"]="2026-01-10"
    try:features(p,t,"1","2","3",date,"home","points")
    except ValueError:pass
    else:raise AssertionError("same-day history admitted")
    print("PASS: raw player history same-day guard and finite pregame features")
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--root",default=".");ap.add_argument("--out",default="nba_raw_distribution_report.json");ap.add_argument("--self-test",action="store_true");a=ap.parse_args()
    self_test()
    if a.self_test:return
    root=Path(a.root)
    raw=load([root/"nba/data/nba_v4_games_2025_26.jsonl.gz",root/"nba/data/nba_v4_games_2026_27.jsonl"])
    tests,coverage=raw_test_games(root)
    events=collections.defaultdict(list);queries=collections.defaultdict(list)
    for g in raw:events[dayof(g)].append(g)
    for g in tests:queries[g["asof"]].append(g)
    player=collections.defaultdict(list);teams=collections.defaultdict(list)
    train={m:([],[]) for m in MARKETS}
    for day in sorted(set(events)|set(queries)):
        # Predict all archived queries as of their own capture date before
        # any target-date outcomes are introduced.
        for g in queries[day]:
            for r in g["rows"]:
                own=r["team"];other=g["away"] if own==g["home"] else g["home"]
                side="home" if own==g["home"] else "away"
                if own not in (g["home"],g["away"]):raise ValueError("foreign archive team")
                r["raw_x"]=features(player,teams,r["id"],own,other,day,side,r["market"])
        for g in events[day]:
            if day>=CUT:continue
            for p in g["players"]:
                if p["min"]<=0:continue
                own=str(p["team"]);side=p["side"];other=str(g["away" if side=="home" else "home"]["id"])
                for m in MARKETS:
                    f=features(player,teams,str(p["id"]),own,other,day,side,m)
                    if f is None:continue
                    # All threshold choices made solely from pregame stat history.
                    stat=STATS[m];prior=np.mean([x[stat] for x in player[str(p["id"])][-5:]])
                    center=round(prior);scale=SCALES[m]
                    ks={MINIMUM[m],*range(max(MINIMUM[m],center-2*scale),min(MAX[m],center+2*scale)+1,scale)}
                    x,y=train[m]
                    for k in sorted(ks):
                        x.append(np.r_[f,k]);y.append(int(p[stat]>=k))
        for g in events[day]:update(g,day,player,teams)
    models={}
    for m,(x,y) in train.items():
        x=np.asarray(x);y=np.asarray(y)
        if len(y)<1000:raise ValueError("insufficient raw training data "+m)
        model=HistGradientBoostingClassifier(max_iter=120,max_leaf_nodes=15,min_samples_leaf=100,
            l2_regularization=12,learning_rate=.05,random_state=17,
            monotonic_cst=[0]*(x.shape[1]-1)+[-1])
        model.fit(x,y);models[m]=model
        print("RAW_TRAIN",m,len(y),flush=True)
    allrows=[];pairs=collections.defaultdict(list);known=0;total=0
    for g in tests:
        for r in g["rows"]:
            total+=1
            if r["raw_x"] is not None:
                q=float(models[r["market"]].predict_proba(np.r_[r["raw_x"],r["k"]][None,:])[0,1])
                r["raw"]=q*r["pactive"];known+=1
            else:r["raw"]=r["p"]
            r["fixed_blend"]=(r["raw"]+r["p"])/2
            r["raw_eligible"]=r["raw_x"] is not None
        allrows.extend(g["rows"])
        for k in ("raw","fixed_blend"):
            new=sorted(g["rows"],key=lambda r:(-r[k],-r["pactive"],r["player"].casefold(),MARKETS.index(r["market"])))[:4]
            pairs[k].append({"day":g["day"],"old":g["rows"][:4],"new":new})
    out={"status":"HISTORICAL_RECONSTRUCTION_ONLY","promotion_allowed":False,"train_cutoff":CUT.isoformat(),
        "raw_coverage":{"known":known,"total":total,**coverage},"results":{}}
    for k,group in pairs.items():
        old=[r for g in group for r in g["old"]];new=[r for g in group for r in g["new"]]
        out["results"][k]={"games":len(group),"old_top4":score(old),"new_top4":score(new,k),
           "same_all_baseline":score(allrows),"same_all_candidate":score(allrows,k),
           "same_old_card_candidate":score(old,k),"delta_hit_rate_ci95":bootstrap(group),
           "market_top4":{m:score([r for r in new if r["market"]==m],k) for m in MARKETS}}
    Path(a.out).write_text(json.dumps(out,indent=2))
    print("RAW_DISTRIBUTION_RESULT",json.dumps(out),flush=True)
if __name__=="__main__":main()
