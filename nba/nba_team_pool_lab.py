#!/usr/bin/env python3
"""Research: model team rebound/assist opportunity pools before allocating
player outcomes. No sportsbook data, changed targets or actual test lineups.
Train pre-Oct 2026; archived 2026-27 diagnostic only, no promotion.
"""
import argparse,collections,json
from pathlib import Path
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier,HistGradientBoostingRegressor
from nba.nba_raw_distribution_lab import CUT,dayof,features,update,raw_test_games
from nba.nba_lineup_shot_distribution_lab import lineup_context
from nba.nba_v4_backtest import load
from nba.nba_top4_independent_audit import read,MARKETS,score,bootstrap
SPECIAL={"rebounds":"reb","assists":"ast"}
Q=(.1,.3,.5,.7,.9)
PARAMS=dict(max_iter=100,max_leaf_nodes=15,min_samples_leaf=100,l2_regularization=15,learning_rate=.06,random_state=17)
def totals(g,side):
    p=[x for x in g["players"] if x["side"]==side]
    return np.array([sum(x[k] for x in p) for k in ("reb","ast","fga","fgm","fta","tov","oreb")],float)
def prior_team(history,tid):
    a=np.asarray(history[tid][-15:])
    if not len(a):return np.zeros(28)
    return np.r_[a[-5:].mean(0),a.mean(0),a.std(0),a[-3:].mean(0)-a.mean(0)]
def pool_features(history,player,own,opp,s,o,home):
    return np.r_[prior_team(history,own),prior_team(history,opp),
        lineup_context(player,"",s,o),float(home)]
def player_features(player,teams,history,pid,own,opp,day,side,m,s,o):
    f=features(player,teams,pid,own,opp,day,side,m)
    if f is None:return None
    stat=SPECIAL[m];h=player[pid][-20:]
    share=[x.get("share_"+stat,0.) for x in h]
    recent=np.asarray(share,float)
    return np.r_[f,lineup_context(player,pid,s,o),recent[-5:].mean(),
        recent.mean(),recent.std(),recent[-3:].mean()-recent.mean(),
        pool_features(history,player,own,opp,s,o,side=="home")]
def add(g,day,player,teams,history):
    update(g,day,player,teams)
    for side in ("home","away"):
        t=totals(g,side);tid=str(g[side]["id"]);history[tid].append(t)
        for p in g["players"]:
            if p["side"]==side and p["min"]>0:
                h=player[str(p["id"])][-1]
                h["share_reb"]=p["reb"]/max(1,t[0])
                h["share_ast"]=p["ast"]/max(1,t[1])
def starters_for(g):
    st=collections.defaultdict(set)
    for r in g["rows"]:
        if r.get("starter_evidence") in ("CONFIRMED_STARTER","EXPECTED_STARTER") and r.get("reported_status")!="OUT":
            st[str(r["team_id"])].add(str(r["player_id"]))
    return {t:sorted(v) for t,v in st.items()}
def integrate(model,x,worlds,k):
    n,w=worlds.shape
    z=np.c_[np.repeat(x,w,axis=0),worlds.reshape(-1),np.repeat(k,w)]
    return model.predict_proba(z)[:,1].reshape(n,w).mean(1)
def self_test():
    class M:
        def predict_proba(self,x):
            p=np.clip((x[:,-2]-x[:,-1])/40.,0,1)
            return np.c_[1-p,p]
    x=np.zeros((2,3));w=np.array([[10,20,30],[20,30,40]])
    assert np.allclose(integrate(M(),x,w,np.array([5,5])),[.375,.625])
    assert np.all(integrate(M(),x,w,np.array([8,8]))<integrate(M(),x,w,np.array([5,5])))
    g={"rows":[{"team_id":"1","player_id":"7","starter_evidence":"CONFIRMED_STARTER"},
               {"team_id":"1","player_id":"7","starter_evidence":"CONFIRMED_STARTER"},
               {"team_id":"1","player_id":"8","starter_evidence":"NOT_VERIFIED"}]}
    assert starters_for(g)=={"1":["7"]}
    print("PASS: pool integration, fixed target monotonicity, archived starter deduplication")
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--root",default=".");ap.add_argument("--out",default="nba_team_pool_report.json");ap.add_argument("--self-test",action="store_true");args=ap.parse_args();self_test()
    if args.self_test:return
    root=Path(args.root)
    raw=load([root/"nba/data/nba_v4_games_2025_26.jsonl.gz",root/"nba/data/nba_v4_games_2026_27.jsonl"])
    tests,coverage=raw_test_games(root);byid={g["id"]:g for g in tests}
    for f in sorted((root/"docs/nba_v5_archive/last").glob("*.json*")):
        for g in read(f).get("games",[]):
            gid=str(g["game_id"])
            if gid in byid:byid[gid]["starters"]=starters_for(g)
    events=collections.defaultdict(list);queries=collections.defaultdict(list)
    for g in raw:events[dayof(g)].append(g)
    for g in tests:queries[g["asof"]].append(g)
    player=collections.defaultdict(list);teams=collections.defaultdict(list);history=collections.defaultdict(list)
    px=[];py=[];train={m:([],[],[]) for m in SPECIAL};known=[]
    for day in sorted(set(events)|set(queries)):
        for g in queries[day]:
            for r in g["rows"]:
                m=r["market"]
                if m not in SPECIAL:continue
                own=r["team"];opp=g["away"] if own==g["home"] else g["home"]
                side="home" if own==g["home"] else "away"
                if own not in (g["home"],g["away"]):raise ValueError("foreign team")
                s=g.get("starters",{}).get(own,[]);o=g.get("starters",{}).get(opp,[])
                if len(s)!=5 or len(o)!=5 or r["id"] not in s:continue
                f=player_features(player,teams,history,r["id"],own,opp,day,side,m,s,o)
                if f is None:continue
                r["pool_x"]=pool_features(history,player,own,opp,s,o,side=="home")
                r["player_x"]=f;known.append(r)
        for g in events[day]:
            if day>=CUT:continue
            st=collections.defaultdict(list)
            for p in g["players"]:
                if p["start"]:st[str(p["team"])].append(str(p["id"]))
            for side,other in (("home","away"),("away","home")):
                own=str(g[side]["id"]);opp=str(g[other]["id"]);s=st[own];o=st[opp]
                if len(s)!=5 or len(o)!=5 or len(history[own])<3 or len(history[opp])<3:continue
                pool=totals(g,side);px.append(pool_features(history,player,own,opp,s,o,side=="home"));py.append(pool[:2])
                for p in g["players"]:
                    if p["side"]!=side or not p["start"] or p["min"]<=0:continue
                    for i,(m,stat) in enumerate(SPECIAL.items()):
                        f=player_features(player,teams,history,str(p["id"]),own,opp,day,side,m,s,o)
                        if f is None:continue
                        x,z,y=train[m]
                        for k in range(1,25 if m=="rebounds" else 21):
                            x.append(np.r_[f,k]);z.append(np.r_[f,pool[i],k]);y.append(int(p[stat]>=k))
        for g in events[day]:add(g,day,player,teams,history)
    px=np.asarray(px);py=np.asarray(py);allrows=[r for g in tests for r in g["rows"]]
    for r in allrows:r["pool"]=r["direct_pool"]=r["blend_pool"]=r["p"]
    for i,m in enumerate(SPECIAL):
        x,z,y=(np.asarray(v) for v in train[m])
        if len(y)<1000 or len(px)<200:raise ValueError("insufficient training")
        pools=[HistGradientBoostingRegressor(**PARAMS,loss="quantile",quantile=q).fit(px,py[:,i]) for q in Q]
        direct=HistGradientBoostingClassifier(**PARAMS,monotonic_cst=[0]*(x.shape[1]-1)+[-1]).fit(x,y)
        cond=HistGradientBoostingClassifier(**PARAMS,monotonic_cst=[0]*(z.shape[1]-1)+[-1]).fit(z,y)
        print("POOL_TRAIN",m,len(y),len(px),flush=True)
        rows=[r for r in known if r["market"]==m]
        if not rows:continue
        player_x=np.stack([r["player_x"] for r in rows]);b=np.stack([r["pool_x"] for r in rows]);k=np.array([r["k"] for r in rows])
        worlds=np.sort(np.maximum(0.,np.column_stack([p.predict(b) for p in pools])),axis=1)
        p=integrate(cond,player_x,worlds,k);d=direct.predict_proba(np.c_[player_x,k])[:,1]
        for r,v,w in zip(rows,p,d):
            r["pool"]=float(v*r["pactive"]);r["direct_pool"]=float(w*r["pactive"]);r["blend_pool"]=(r["p"]+r["pool"])/2
    out={"status":"DIAGNOSTIC_ONLY","promotion_allowed":False,"training_cutoff":CUT.isoformat(),
         "coverage":{"modeled":len(known),"eligible_special":sum(r["market"] in SPECIAL for r in allrows),**coverage},"results":{}}
    for k in ("pool","direct_pool","blend_pool"):
        pairs=[]
        for g in tests:
            rows=g["rows"];new=sorted(rows,key=lambda r:(-r[k],-r["pactive"],r["player"].casefold(),MARKETS.index(r["market"])))[:4]
            pairs.append({"day":g["day"],"old":rows[:4],"new":new})
        old=[r for g in pairs for r in g["old"]];new=[r for g in pairs for r in g["new"]]
        out["results"][k]={"games":len(pairs),"old_top4":score(old),"new_top4":score(new,k),
            "known_special_baseline":score(known),"known_special_candidate":score(known,k),
            "same_market":{m:{"old":score([r for r in known if r["market"]==m]),"new":score([r for r in known if r["market"]==m],k)} for m in SPECIAL},
            "fixed_old_card_probabilities":score(old,k),"delta_hit_rate_ci95":bootstrap(pairs),
            "market_top4":{m:score([r for r in new if r["market"]==m],k) for m in MARKETS}}
    Path(args.out).write_text(json.dumps(out,indent=2));print("POOL_RESULT",json.dumps(out),flush=True)
if __name__=="__main__":main()
