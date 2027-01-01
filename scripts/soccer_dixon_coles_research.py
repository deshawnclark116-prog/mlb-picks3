#!/usr/bin/env python3
"""Dixon-Coles low-score joint distribution challenger; frozen goals only."""
import argparse,collections,datetime as dt,json,math,random
from pathlib import Path

VERSION="SOCCER_DIXON_COLES_LOW_SCORE_A"
EVAL_START=dt.date(2026,12,1)
GRID=[i/100 for i in range(-20,21)]
PROTOCOL={"primary":"three_way_logloss","secondary":["three_way_brier","draw_class_brier"],
          "minimum_prospective_matches":1000,"minimum_distinct_dates":30,"cluster":"match_date",
          "prospective_only_for_promotion":True,"fixed_bootstrap_draws":2000}

def tau(h,a,x,y,r):
    if x==0 and y==0:return 1-h*a*r
    if x==0 and y==1:return 1+h*r
    if x==1 and y==0:return 1+a*r
    if x==1 and y==1:return 1-r
    return 1.

def feasible(h,a,r):
    # Keep all exact low-score cells strictly positive.
    lo=max(-.2,-.999/max(h,a,1e-9))
    hi=min(.2,.999/max(h*a,1e-9))
    return min(hi,max(lo,r))

def poisson(lam):
    p=math.exp(-lam);a=[p]
    for i in range(1,61):
        p*=lam/i;a.append(p)
    if abs(sum(a)-1)>1e-8:raise ValueError("goal distribution tail")
    return a

def distribution(h,a,r):
    if not all(math.isfinite(v) and 0<v<=15 for v in (h,a)):raise ValueError("invalid goal rate")
    r=feasible(h,a,r);px=poisson(h);py=poisson(a)
    p=[0.,0.,0.]
    for x,v in enumerate(px):
        for y,w in enumerate(py):
            p[0 if x>y else 1 if x==y else 2]+=v*w*tau(h,a,x,y,r)
    if min(p)<0 or abs(sum(p)-1)>1e-7:raise ValueError("invalid joint distribution")
    return [x/sum(p) for x in p]

def fit(rows,prior=0.):
    def objective(r):
        score=-30*(r-prior)**2
        for x in rows:
            t=tau(x["h"],x["a"],x["gh"],x["ga"],r)
            if t<=0 or feasible(x["h"],x["a"],r)!=r:return -math.inf
            score+=math.log(t)
        return score
    return max(GRID,key=lambda r:(objective(r),-abs(r-prior),-abs(r)))

def day(x):return dt.date.fromisoformat(str(x)[:10])

def read(root):
    originals=Path(root)/"originals";grades=Path(root)/"grades"
    rows=[];errors=collections.Counter()
    for path in sorted(grades.glob("*.json")):
        gf=json.loads(path.read_text());op=originals/path.name
        if not op.exists():errors["MISSING_ORIGINAL"]+=1;continue
        o=json.loads(op.read_text());f=o["forecast"]
        if o["id"]!=gf["id"] or o["captured_at_utc"]!=gf["original_captured_at_utc"] or f["league"]!=gf["league"] or f["date"]!=gf["date"]:
            raise ValueError("identity mismatch")
        capture=day(o["captured_at_utc"]);date=day(f["date"])
        if capture>=date:errors["NOT_STRICT_PRIOR_DAY"]+=1;continue
        try:
            h,a=float(f["expectedHomeGoals"]),float(f["expectedAwayGoals"])
            p=[float(f["probabilities"][k]) for k in ("home","draw","away")]
            gh,ga=int(gf["final_home_goals"]),int(gf["final_away_goals"])
        except (KeyError,TypeError,ValueError):errors["INVALID_NUMERIC"]+=1;continue
        if not (0<h<=15 and 0<a<=15 and all(math.isfinite(v) and v>=0 for v in p) and abs(sum(p)-1)<.001 and gh>=0 and ga>=0):
            errors["INVALID_NUMERIC"]+=1;continue
        y=0 if gh>ga else 1 if gh==ga else 2
        rows.append({"id":o["id"],"league":f["league"],"capture":capture,"date":date,"h":h,"a":a,"p":[v/sum(p) for v in p],"gh":gh,"ga":ga,"y":y})
    return rows,dict(errors)

def logloss(p,y):return -math.log(max(1e-9,p[y]))
def brier(p,y):return sum((v-int(i==y))**2 for i,v in enumerate(p))
def summarize(rows):
    if not rows:return {}
    out={"n":len(rows),"dates":len({x["date"] for x in rows})}
    for arm in ("p","independent","dc"):
        out[arm]={"logloss":sum(logloss(r[arm],r["y"]) for r in rows)/len(rows),
            "brier":sum(brier(r[arm],r["y"]) for r in rows)/len(rows),
            "draw_brier":sum((r[arm][1]-int(r["y"]==1))**2 for r in rows)/len(rows),
            "draw_mean":sum(r[arm][1] for r in rows)/len(rows),
            "accuracy":sum(max(range(3),key=lambda i:r[arm][i])==r["y"] for r in rows)/len(rows)}
    out["actual_draw_rate"]=sum(r["y"]==1 for r in rows)/len(rows)
    blocks=collections.defaultdict(lambda:[0.,0])
    for r in rows:
        b=blocks[r["date"]];b[0]+=logloss(r["dc"],r["y"])-logloss(r["p"],r["y"]);b[1]+=1
    if len(blocks)>=12:
        v=list(blocks.values());rng=random.Random(20261231);res=[]
        for _ in range(2000):
            draw=[v[rng.randrange(len(v))] for _ in v]
            res.append(sum(x[0] for x in draw)/sum(x[1] for x in draw))
        res.sort();out["date_cluster_logloss_delta_95"]=[res[49],res[1949]]
    return out

def run(root):
    rows,errors=read(root);buckets=collections.defaultdict(list)
    for r in rows:buckets[r["capture"]].append(r)
    results=[]
    for capture,rs in sorted(buckets.items()):
        if capture<EVAL_START:continue
        history=[r for r in rows if r["date"]<=capture-dt.timedelta(days=2)]
        # Shared immutable data; historical result availability assumed after 2 calendar days.
        global_r=fit(history) if history else 0.
        leagues=collections.defaultdict(list)
        for r in history:leagues[r["league"]].append(r)
        fitted={}
        for r in rs:
            l=r["league"]
            if l not in fitted:fitted[l]=fit(leagues[l],global_r) if len(leagues[l])>=30 else global_r
            results.append({**r,"independent":distribution(r["h"],r["a"],0.),
                            "dc":distribution(r["h"],r["a"],fitted[l]),"rho":fitted[l]})
    return {"version":VERSION,"production_changed":False,"promotion_eligible":False,
        "historical_reconstruction":True,"actual_prior_grade_availability_not_contemporaneously_verified":True,
        "matched_rows":len(results),"source_rows":len(rows),"excluded":errors,"protocol":PROTOCOL,
        "score":summarize(results),"rho_counts":dict(collections.Counter(str(r["rho"]) for r in results))}
def main():
    p=argparse.ArgumentParser();p.add_argument("--root",default="docs/soccer_wide");p.add_argument("--out",required=True)
    a=p.parse_args();r=run(a.root);Path(a.out).write_text(json.dumps(r,indent=2,allow_nan=False)+"\n")
    print("SOCCER_DIXON_COLES_REAL_REPLAY",json.dumps(r,sort_keys=True))
if __name__=="__main__":main()
