#!/usr/bin/env python3
"""Final diagnostic: combine frozen specialist probabilities, same exact targets.
This is a composition of already-consulted hypotheses, NOT an untouched holdout.
No parameter search, no production changes. Retain each existing arm separately.
"""
import argparse,collections,json,sys,tempfile
from pathlib import Path
import numpy as np
from nba import nba_lineup_shot_distribution_lab as shots
from nba import nba_team_pool_lab as pools
from nba.nba_raw_distribution_lab import raw_test_games
from nba.nba_top4_independent_audit import MARKETS,score,bootstrap

def run_component(module,root,out):
    captured=[]
    def capture(root):
        games,coverage=raw_test_games(root)
        captured.extend(games)
        return games,coverage
    old=module.raw_test_games;argv=sys.argv[:]
    try:
        module.raw_test_games=capture
        sys.argv=[module.__name__,"--root",str(root),"--out",str(out)]
        module.main()
    finally:
        module.raw_test_games=old;sys.argv=argv
    return captured
def rowkey(r):return (r["id"],r["market"],r["k"])
def join(shoot,pool):
    pp={g["id"]:g for g in pool}
    assert len(pp)==len(pool)==len(shoot)
    for g in shoot:
        other=pp[g["id"]]
        assert g["day"]==other["day"]
        b={rowkey(r):r for r in other["rows"]}
        assert len(b)==len(other["rows"])==len(g["rows"])
        for r in g["rows"]:
            z=b[rowkey(r)]
            assert r["y"]==z["y"] and r["played"]==z["played"] and r["p"]==z["p"]
            m=r["market"]
            r["shooting_only"]=r["blend"]
            r["pool_only"]=z["direct_pool"]
            r["combined"]=r["blend"] if m=="three_pointers_made" else z["direct_pool"] if m in pools.SPECIAL else r["p"]
            r["combined_shrunk"]=r["blend"] if m=="three_pointers_made" else (r["p"]+z["direct_pool"])/2 if m in pools.SPECIAL else r["p"]
    return shoot
def ranking(rows,k):
    return sorted(rows,key=lambda r:(-r[k],-r["pactive"],r["player"].casefold(),MARKETS.index(r["market"])))[:4]
def paired(games,k):
    return [{"day":g["day"],"old":g["rows"][:4],"new":ranking(g["rows"],k)} for g in games]
def ci_brier(groups,k):
    days=collections.defaultdict(lambda:[0.,0])
    for g in groups:
        a=sum((r["p"]-r["y"])**2 for r in g["old"])
        b=sum((r[k]-r["y"])**2 for r in g["new"])
        days[g["day"]][0]+=b-a;days[g["day"]][1]+=len(g["old"])
    if len(days)<5:return None
    v=np.asarray(list(days.values()));rng=np.random.default_rng(20261202)
    draws=v[rng.integers(0,len(v),(2000,len(v)))].sum(1)
    return np.quantile(draws[:,0]/draws[:,1],[.025,.975]).tolist()
def summary(games,k):
    pairs=paired(games,k)
    old=[r for g in pairs for r in g["old"]];new=[r for g in pairs for r in g["new"]]
    allrows=[r for g in games for r in g["rows"]]
    return {"games":len(pairs),"old_top4":score(old),"new_top4":score(new,k),
       "same_all_baseline":score(allrows),"same_all_candidate":score(allrows,k),
       "same_old_card_candidate":score(old,k),"delta_hit_rate_ci95":bootstrap(pairs),
       "delta_brier_ci95":ci_brier(pairs,k),
       "old_card_hist":dict(collections.Counter(sum(r["y"] for r in g["old"]) for g in pairs)),
       "new_card_hist":dict(collections.Counter(sum(r["y"] for r in g["new"]) for g in pairs)),
       "same_market":{m:{"old":score([r for r in allrows if r["market"]==m]),
                         "new":score([r for r in allrows if r["market"]==m],k)} for m in MARKETS}}
def self_test():
    base={"id":"1","market":"three_pointers_made","k":1,"p":.6,"y":1,"played":True,"blend":.7}
    x=[{"id":"1","day":"2026-11-10","rows":[base.copy()]}]
    z=[{"id":"1","day":"2026-11-10","rows":[{**base,"direct_pool":.6}]}]
    q=join(x,z)[0]["rows"][0]
    assert q["combined"]==.7 and q["pool_only"]==.6 and q["k"]==1
    print("PASS: exact target join, original outcome and probability identity")
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--root",default=".");ap.add_argument("--out",default="nba_specialist_final_report.json");ap.add_argument("--self-test",action="store_true");a=ap.parse_args()
    self_test()
    if a.self_test:return
    with tempfile.TemporaryDirectory() as tmp:
        shoot=run_component(shots,Path(a.root),Path(tmp)/"shot.json")
        pool=run_component(pools,Path(a.root),Path(tmp)/"pool.json")
    games=join(shoot,pool)
    out={"status":"CONSULTED_HISTORICAL_DIAGNOSTIC_ONLY","promotion_allowed":False,
         "primary_forward_candidate_unchanged":"shooting blend",
         "results":{k:summary(games,k) for k in ("shooting_only","pool_only","combined","combined_shrunk")}}
    Path(a.out).write_text(json.dumps(out,indent=2))
    print("FINAL_SPECIALIST_RESULT",json.dumps(out),flush=True)
if __name__=="__main__":main()
