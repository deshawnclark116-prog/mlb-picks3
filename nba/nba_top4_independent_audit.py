#!/usr/bin/env python3
"""Audit today's four-market NBA V5 card and test a separate reach model.
Frozen archived targets only: no safe lines, no book data, no future outcomes.
Retrospective diagnostics, not prospective proof. Does not modify production.
"""
import argparse,collections,gzip,json,math
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from nba.nba_v5_exact_card_audit import whole
MARKETS=("points","rebounds","assists","three_pointers_made")
MINIMUM=dict(zip(MARKETS,(6,3,2,1)))
ET=ZoneInfo("America/New_York")
def read(p):
    if p.suffix==".gz":
        with gzip.open(p,"rt") as f:return json.load(f)
    return json.loads(p.read_text())
def stamp(s):return datetime.fromisoformat(s.replace("Z","+00:00"))
def finite(v,default=np.nan):
    return float(v) if isinstance(v,(int,float)) and math.isfinite(v) else default
def select(g,grade):
    actuals={(str(r["player_id"]),r["market"]):r for r in grade["rows"]}
    seen=set();out=[]
    for r in g["rows"]:
        m=r.get("market");pactive=finite(r.get("p_active"))
        if m not in MINIMUM or r.get("reported_status")=="OUT" or not pactive>=.75:continue
        if r.get("starter_evidence") not in ("CONFIRMED_STARTER","EXPECTED_STARTER"):continue
        mean=finite(r.get("mean"))
        if not mean>=0:continue
        k=whole(mean)
        if k<MINIMUM[m]:continue
        lat=r.get("cdf_lattice") or {};cdf=lat.get("cdf") or []
        if lat.get("step")!=1 or not cdf:continue
        cond=0. if k>len(cdf) else 1-finite(cdf[k-1])
        if not 0<=cond<=1:continue
        reach=r.get("reach_probabilities") or {}
        contract="DNP_INCLUSIVE" if reach.get("whole_projection")==k else "CONDITIONAL_FALLBACK"
        p=finite(reach.get("probability_including_dnp")) if contract=="DNP_INCLUSIVE" else cond
        if not 0<=p<=1:continue
        key=(str(r["player_id"]),m)
        if key in seen:raise ValueError("duplicate player market")
        seen.add(key)
        a=actuals.get(key)
        if a is None:raise ValueError("missing grade for archived target")
        played=bool(a.get("played"))
        if played and not isinstance(a.get("actual"),(int,float)):raise ValueError("missing played outcome")
        out.append({"id":key[0],"player":r["player"],"market":m,"k":k,"p":p,"cond":cond,
             "pactive":pactive,"mean":mean,"confirmed":r["starter_evidence"]=="CONFIRMED_STARTER",
             "contract":contract,"played":played,"actual":a.get("actual"),
             "y":int(played and a["actual"]>=k),"causes":a.get("causes") or [],
             "minutes":finite(r.get("minutes_mean")),"minutes_actual":finite(a.get("minutes_actual")),
             "p10":finite(r.get("p10")),"p90":finite(r.get("p90")),
             "fga":finite(r.get("fga_mean")),"three_attempts":finite(r.get("three_attempts_mean")),
             "role_change":(r.get("role_change") or {}).get("status")=="ROLE_CHANGE_CANDIDATE",
             "arch":(r.get("archetype") or {}).get("role_class","UNKNOWN"),
             "n_prior":finite(r.get("prior_history_n")),
             "minutes_r2":finite((r.get("uncertainty_audit") or {}).get("minutes_association_r2"))})
    return sorted(out,key=lambda r:(-r["p"],-r["pactive"],r["player"].casefold(),MARKETS.index(r["market"])))
def collect(root,kind):
    arc=root/"docs/nba_v5_archive"/kind;gr=root/"docs/nba_v5_grades"/kind
    games=[];counts=collections.Counter()
    for path in sorted(arc.glob("*.json*")):
        for g in read(path).get("games",[]):
            counts["archives"]+=1
            gid=str(g["game_id"]);gp=gr/(gid+".json")
            if not gp.exists():counts["missing_grade"]+=1;continue
            grade=read(gp)
            if str(grade["game_id"])!=gid:raise ValueError("game ID mismatch")
            if stamp(g["forecast_at_utc"])>=stamp(g["tipoff_utc"]):
                counts["post_tip"]+=1;continue
            if grade.get("forecast_at_utc")!=g.get("forecast_at_utc"):
                counts["grade_timestamp_mismatch"]+=1;continue
            rows=select(g,grade)
            counts["graded_pretip"]+=1
            if not rows:counts["no_eligible"]+=1
            if len(rows)<4:counts["short_card"]+=1
            games.append({"id":gid,"day":stamp(g["tipoff_utc"]).astimezone(ET).date().isoformat(),
                "tip":g["tipoff_utc"],"rows":rows,"grade":grade["rows"]})
    return sorted(games,key=lambda g:(g["day"],g["tip"],g["id"])),dict(counts)
def score(rows,key="p"):
    n=len(rows)
    if not n:return {"n":0}
    q=np.array([r[key] for r in rows]);y=np.array([r["y"] for r in rows])
    active=[r for r in rows if r["played"]];w=int(y.sum())
    return {"n":n,"played":len(active),"dnp":n-len(active),"hits":w,"hit_rate":w/n,
        "played_only_hit_rate":w/len(active) if active else None,
        "avg_p":float(q.mean()),"brier":float(np.mean((q-y)**2)),
        "logloss":float(np.mean(-(y*np.log(np.clip(q,1e-6,1-1e-6))+(1-y)*np.log(np.clip(1-q,1e-6,1-1e-6)))))}
def audit(games):
    rows=[r for g in games for r in g["rows"][:4]]
    c=collections.Counter(c for r in rows if r["played"] and not r["y"] for c in r["causes"])
    full=[g for g in games if len(g["rows"])>=4]
    hitcard=collections.Counter(sum(r["y"] for r in g["rows"][:4]) for g in full)
    return {"top4":score(rows),"all_eligible":score([r for g in games for r in g["rows"]]),
        "full_cards":len(full),"card_hit_histogram":dict(hitcard),
        "markets":{m:score([r for r in rows if r["market"]==m]) for m in MARKETS},
        "confirmed":score([r for r in rows if r["confirmed"]]),
        "expected":score([r for r in rows if not r["confirmed"]]),
        "by_rank":{str(i+1):score([g["rows"][i] for g in games if len(g["rows"])>i]) for i in range(4)},
        "miss_causes":dict(c),"target_one_threes":score([r for r in rows if r["market"]=="three_pointers_made" and r["k"]==1]),
        "fallback":score([r for r in rows if r["contract"]!="DNP_INCLUSIVE"])}
def features(r,hist):
    h=list(hist[(r["id"],r["market"])])
    # Only previously graded played games, at the unchanged current target.
    def prior(n):
        a=h[-n:]
        if not a:return [0.,.5,0.,0.,0.,0.]
        v=np.array([x[0] for x in a]);mins=np.array([x[1] for x in a])
        err=np.array([x[2] for x in a]);err=err[np.isfinite(err)]
        return [len(a),(sum(v>=r["k"])+3)/(len(a)+6),np.mean(v)-r["k"],np.std(v),
                np.mean(mins),np.mean(err) if len(err) else 0.]
    k=r["k"];m=r["market"]
    return np.array([r["p"],r["cond"],r["pactive"],k,r["mean"]-k,r["minutes"],r["p90"]-r["p10"],
        r["fga"],r["three_attempts"],r["minutes_r2"],r["n_prior"],float(r["confirmed"]),
        float(r["role_change"]),float(r["contract"]=="DNP_INCLUSIVE"),
        *[float(m==x) for x in MARKETS],*prior(5),*prior(15),*prior(40)],float)
def fit(train_x,y,test_x):
    x=np.nan_to_num(np.asarray(train_x),nan=-999,posinf=-999,neginf=-999)
    z=np.nan_to_num(np.asarray(test_x),nan=-999,posinf=-999,neginf=-999)
    l=make_pipeline(StandardScaler(),LogisticRegression(C=.08,max_iter=1000))
    t=HistGradientBoostingClassifier(max_iter=70,max_leaf_nodes=7,min_samples_leaf=75,l2_regularization=20,random_state=17)
    return l.fit(x,y).predict_proba(z)[:,1],t.fit(x,y).predict_proba(z)[:,1]
def bootstrap(pairs):
    # Paired date-block resampling; cards and teammates are not independent.
    day=collections.defaultdict(list)
    for g in pairs:day[g["day"]].append(g)
    vals=[]
    for g in day.values():
        vals.append([sum(sum(r["y"] for r in z["new"])-sum(r["y"] for r in z["old"]) for z in g),
                     sum(len(z["old"]) for z in g)])
    if len(vals)<5:return None
    v=np.array(vals);rng=np.random.default_rng(20261202);ix=rng.integers(0,len(v),size=(2000,len(v)))
    a=v[ix].sum(1);return np.quantile(a[:,0]/a[:,1],[.025,.975]).tolist()
def tournament(games):
    by=collections.defaultdict(list)
    for g in games:by[g["day"]].append(g)
    days=sorted(by);hist=collections.defaultdict(lambda:collections.deque(maxlen=40))
    tx=[];ty=[];results=collections.defaultdict(list);full_rows=[]
    hold=days[int(len(days)*.60)] if days else None
    for day in days:
        for g in by[day]:
            for r in g["rows"]:r["x"]=features(r,hist)
        # Freeze training data from previous days. No current-day update until every prediction is made.
        if day>=hold and len(tx)>=300 and len(set(ty))==2:
            for g in by[day]:
                rows=g["rows"]
                if len(rows)<4:continue
                x=np.stack([r["x"] for r in rows]);l,t=fit(tx,ty,x)
                for i,r in enumerate(rows):
                    # All models predict exact original target. History features never lower it.
                    r["logistic"]=float(l[i]);r["tree"]=float(t[i])
                    r["blend"]=float((r["p"]+l[i]+t[i])/3)
                    r["empirical"]=float(.5*r["p"]+.5*r["x"][-5]*r["pactive"])
                full_rows.extend(rows)
                for k in ("logistic","tree","blend","empirical"):
                    new=sorted(rows,key=lambda r:(-r[k],-r["pactive"],r["player"].casefold(),MARKETS.index(r["market"])))[:4]
                    results[k].append({"day":day,"old":rows[:4],"new":new})
        for g in by[day]:
            for r in g["rows"]:tx.append(r["x"]);ty.append(r["y"])
            # Use all played grade rows, not only historical featured picks.
            for a in g["grade"]:
                if a.get("market") not in MARKETS or not a.get("played") or not isinstance(a.get("actual"),(int,float)):continue
                mn=finite(a.get("minutes_actual"),0.);fm=finite(a.get("minutes_forecast"))
                hist[(str(a["player_id"]),a["market"])].append((a["actual"],mn,mn-fm))
    o={"holdout_start_et":hold,"paired_results":{},"promotion_allowed":False,
       "note":"Already observed archive; prequential diagnostic only. Fit prior dates, no threshold substitutions."}
    for k,pairs in results.items():
        old=[r for g in pairs for r in g["old"]];new=[r for g in pairs for r in g["new"]]
        o["paired_results"][k]={"games":len(pairs),"baseline":score(old),"candidate":score(new,k),
            "same_rows_baseline":score(full_rows),"same_rows_candidate":score(full_rows,k),
            "fixed_old_card_candidate_probabilities":score(old,k),
            "hit_delta_day_block_ci95":bootstrap(pairs),
            "changed_selections":sum(len({(r["id"],r["market"]) for r in g["old"]}-{(r["id"],r["market"]) for r in g["new"]}) for g in pairs)}
    return o
def self_test():
    base={"player_id":"1","player":"P","market":"three_pointers_made","mean":1.5,"p_active":.9,
          "reported_status":"ACTIVE","starter_evidence":"EXPECTED_STARTER",
          "cdf_lattice":{"step":1,"cdf":[.25,.7,1.]},
          "reach_probabilities":{"whole_projection":1,"probability_including_dnp":.675}}
    g={"rows":[base,{**base,"market":"steals"}]}
    grade={"rows":[{"player_id":"1","market":"three_pointers_made","played":True,"actual":1}]}
    r=select(g,grade)
    assert len(r)==1 and r[0]["k"]==1 and r[0]["y"]==1 and r[0]["p"]==.675
    hist=collections.defaultdict(list)
    f=features(r[0],hist)
    assert np.array_equal(f,features({**r[0],"actual":100,"y":0,"minutes_actual":48},hist),equal_nan=True)
    assert r[0]["confirmed"] is False
    print("PASS: four markets, expected starters, original rounding, no target outcome features")
def main():
    a=argparse.ArgumentParser();a.add_argument("--root",default=".");a.add_argument("--out",default="nba_top4_independent_audit.json");a.add_argument("--self-test",action="store_true");args=a.parse_args()
    self_test()
    if args.self_test:return
    out={"schema":"NBA_TOP4_INDEPENDENT_RESEARCH_V1","production_changes":False,"sources":{}}
    for kind in ("first","last"):
        games,counts=collect(Path(args.root),kind)
        out["sources"][kind]={"coverage":counts,"audit":audit(games)}
        print("AUDIT",kind,json.dumps(out["sources"][kind]),flush=True)
        if kind=="last":
            out["tournament"]=tournament(games)
            print("TOURNAMENT",json.dumps(out["tournament"]),flush=True)
    Path(args.out).write_text(json.dumps(out,indent=2))
if __name__=="__main__":main()
