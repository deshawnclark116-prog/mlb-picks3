#!/usr/bin/env python3
"""NBA lineup-conditioned shot opportunity distribution research.
Distinct from old resampled 3PA branch: learn complete discrete attempt
survival curves from pre-October data, with pretip five-man composition.
Exact original 3PM target stays fixed; other markets remain incumbent.
Historical starter labels train the model, test lineup evidence is frozen.
"""
import argparse,collections,json
from pathlib import Path
import numpy as np
from scipy.stats import betabinom
from sklearn.ensemble import HistGradientBoostingClassifier
from nba.nba_raw_distribution_lab import CUT,dayof,features,update,raw_test_games
from nba.nba_v4_backtest import load
from nba.nba_top4_independent_audit import read,MARKETS,score,bootstrap
MAX_ATT=24
PARAMS=dict(max_iter=100,max_leaf_nodes=15,min_samples_leaf=110,l2_regularization=15,learning_rate=.06,random_state=17)
def profile(h):
    h=h[-12:]
    if not h:return np.array([18.,.10,.35,.13,.18])
    mins=sum(float(p["min"]) for p in h)
    den=max(1.,mins)
    return np.array([mins/len(h),sum(p["tpa"] for p in h)/den,
        sum(p["fga"] for p in h)/den,sum(p["ast"] for p in h)/den,
        sum(p["reb"] for p in h)/den])
def lineup_context(player,pid,own,other):
    mates=[profile(player[p]) for p in own if p!=pid]
    opp=[profile(player[p]) for p in other]
    m=np.asarray(mates) if mates else np.zeros((0,5))
    o=np.asarray(opp) if opp else np.zeros((0,5))
    ownmean=m.mean(0) if len(m) else np.zeros(5)
    oppmean=o.mean(0) if len(o) else np.zeros(5)
    return np.r_[len(own),len(other),sum(bool(player[p]) for p in own),
        sum(bool(player[p]) for p in other),ownmean,oppmean,
        m[:,1].max() if len(m) else 0.,m[:,2].max() if len(m) else 0.]
def ability(h):
    # Frozen shrinkage: 60 league-average pseudo-attempts and a 20-game
    # half-life on older attempts. Beta posterior is integrated analytically.
    a,b=60*.36,60*.64
    for j,p in enumerate(reversed(h[-80:])):
        w=2**(-j/20.)
        a+=w*p["tpm"];b+=w*(p["tpa"]-p["tpm"])
    return a,b
def attempt_pmf(model,x):
    n=len(x)
    z=np.c_[np.repeat(x,MAX_ATT,axis=0),np.tile(np.arange(1,MAX_ATT+1),n)]
    q=model.predict_proba(z)[:,1].reshape(n,MAX_ATT)
    q=np.minimum.accumulate(np.clip(q,0,1),axis=1)
    # Last bucket absorbs 24+ attempts; report tail probability.
    return -np.diff(np.c_[np.ones(n),q,np.zeros(n)],axis=1)
def made_survival(pmf,k,a,b):
    n=np.arange(len(pmf))
    return float(np.sum(pmf*betabinom.sf(k-1,n,a,b)))
def self_test():
    class M:
        def predict_proba(self,x):
            p=np.maximum(0,1-x[:,-1]/8.)
            return np.c_[1-p,p]
    p=attempt_pmf(M(),np.zeros((1,4)))[0]
    assert np.all(p>=0) and abs(p.sum()-1)<1e-9
    assert made_survival(p,1,20,40)>made_survival(p,2,20,40)>0
    assert made_survival(p,1,40,20)>made_survival(p,1,20,40)
    h=[{"tpm":2,"tpa":4}]*5
    a,b=ability(h);assert a/(a+b)>.36
    print("PASS: normalized attempt distribution, monotonic made-three survival, portable shooting prior")
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--root",default=".");ap.add_argument("--out",default="nba_lineup_shot_distribution_report.json");ap.add_argument("--self-test",action="store_true");args=ap.parse_args()
    self_test()
    if args.self_test:return
    root=Path(args.root)
    raw=load([root/"nba/data/nba_v4_games_2025_26.jsonl.gz",root/"nba/data/nba_v4_games_2026_27.jsonl"])
    tests,coverage=raw_test_games(root)
    # Recover the exact originally observed starters, not eventual box-score starters.
    testmap={g["id"]:g for g in tests}
    for f in sorted((root/"docs/nba_v5_archive/last").glob("*.json*")):
        for g in read(f).get("games",[]):
            gid=str(g["game_id"])
            if gid not in testmap:continue
            t=testmap[gid];star=collections.defaultdict(set)
            for r in g["rows"]:
                if r.get("starter_evidence") in ("CONFIRMED_STARTER","EXPECTED_STARTER") and r.get("reported_status")!="OUT":
                    star[str(r["team_id"])].add(str(r["player_id"]))
            t["starters"]={k:sorted(v) for k,v in star.items()}
    events=collections.defaultdict(list);queries=collections.defaultdict(list)
    for g in raw:events[dayof(g)].append(g)
    for g in tests:queries[g["asof"]].append(g)
    player=collections.defaultdict(list);teams=collections.defaultdict(list)
    xx=[];yy=[];dx=[];dy=[];known=[]
    for day in sorted(set(events)|set(queries)):
        for g in queries[day]:
            for r in g["rows"]:
                if r["market"]!="three_pointers_made":continue
                own=r["team"];other=g["away"] if own==g["home"] else g["home"]
                side="home" if own==g["home"] else "away"
                f=features(player,teams,r["id"],own,other,day,side,r["market"])
                starters=g.get("starters",{});s=starters.get(own,[]);o=starters.get(other,[])
                if f is None or len(s)!=5 or len(o)!=5 or r["id"] not in s:continue
                r["x"]=np.r_[f,lineup_context(player,r["id"],s,o)]
                r["ab"]=ability(player[r["id"]]);known.append(r)
        for g in events[day]:
            if day>=CUT:continue
            starters=collections.defaultdict(list)
            for p in g["players"]:
                if p["start"]:starters[str(p["team"])].append(str(p["id"]))
            for p in g["players"]:
                if not p["start"] or p["min"]<=0:continue
                own=str(p["team"]);side=p["side"];other=str(g["away" if side=="home" else "home"]["id"])
                s,o=starters[own],starters[other]
                if len(s)!=5 or len(o)!=5:continue
                pid=str(p["id"])
                f=features(player,teams,pid,own,other,day,side,"three_pointers_made")
                if f is None:continue
                z=np.r_[f,lineup_context(player,pid,s,o)]
                for k in range(1,MAX_ATT+1):
                    xx.append(np.r_[z,k]);yy.append(int(p["tpa"]>=k))
                for k in range(1,13):
                    dx.append(np.r_[z,k]);dy.append(int(p["tpm"]>=k))
        for g in events[day]:update(g,day,player,teams)
    x=np.asarray(xx);d=np.asarray(dx)
    if len(yy)<1000:raise ValueError("insufficient shot training data")
    params={**PARAMS,"monotonic_cst":[0]*(x.shape[1]-1)+[-1]}
    model=HistGradientBoostingClassifier(**params).fit(x,yy)
    direct=HistGradientBoostingClassifier(**params).fit(d,dy)
    print("SHOT_TRAIN",len(yy),len(dy),flush=True)
    allrows=[r for g in tests for r in g["rows"]]
    for r in allrows:r["factorized"]=r["direct"]=r["blend"]=r["p"]
    if known:
        z=np.stack([r["x"] for r in known]);pmf=attempt_pmf(model,z)
        q=direct.predict_proba(np.c_[z,[r["k"] for r in known]])[:,1]
        for r,dist,directp in zip(known,pmf,q):
            a,b=r["ab"]
            r["factorized"]=made_survival(dist,r["k"],a,b)*r["pactive"]
            r["direct"]=float(directp*r["pactive"])
            r["blend"]=(r["p"]+r["factorized"])/2
            r["attempt_mean"]=float(np.dot(dist,np.arange(len(dist))))
    out={"status":"DIAGNOSTIC_ONLY","promotion_allowed":False,"training_cutoff":CUT.isoformat(),
        "coverage":{"modeled_threes":len(known),"all_threes":sum(r["market"]=="three_pointers_made" for r in allrows),**coverage},
        "results":{}}
    for k in ("factorized","direct","blend"):
        pairs=[]
        for g in tests:
            rows=g["rows"];new=sorted(rows,key=lambda r:(-r[k],-r["pactive"],r["player"].casefold(),MARKETS.index(r["market"])))[:4]
            pairs.append({"day":g["day"],"old":rows[:4],"new":new})
        old=[r for g in pairs for r in g["old"]];new=[r for g in pairs for r in g["new"]]
        out["results"][k]={"games":len(pairs),"old_top4":score(old),"new_top4":score(new,k),
            "known_threes_baseline":score(known),"known_threes_candidate":score(known,k),
            "fixed_old_card_probabilities":score(old,k),"delta_hit_rate_ci95":bootstrap(pairs),
            "market_top4":{m:score([r for r in new if r["market"]==m],k) for m in MARKETS}}
    Path(args.out).write_text(json.dumps(out,indent=2))
    print("SHOT_RESULT",json.dumps(out),flush=True)
if __name__=="__main__":main()
