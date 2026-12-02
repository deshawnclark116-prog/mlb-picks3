#!/usr/bin/env python3
"""Independent lineup identity and opportunity allocation test.
Learn individual stat share adjustments from prior same-team co-appearances.
No current-game minutes, scores or eventual roster are inputs at test time.
Unlike aggregate archetype composition, teammate IDs enter via shrunken
historical associations. Associations are not causal on/off estimates.
"""
import argparse,collections,json,math
from pathlib import Path
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from nba.nba_raw_distribution_lab import CUT,dayof,features,update,raw_test_games
from nba.nba_lineup_shot_distribution_lab import lineup_context
from nba.nba_team_pool_lab import starters_for
from nba.nba_v4_backtest import load
from nba.nba_top4_independent_audit import read,MARKETS,score,bootstrap
STATS={"points":"pts","rebounds":"reb","assists":"ast","three_pointers_made":"tpm"}
LIMITS={"points":45,"rebounds":24,"assists":20,"three_pointers_made":12}
PARAMS=dict(max_iter=100,max_leaf_nodes=15,min_samples_leaf=110,l2_regularization=15,learning_rate=.06,random_state=17)
class Interactions:
    def __init__(self):
        self.h=collections.defaultdict(list)
    def vector(self,pid,team,starters,stat):
        # Actual historical starts only, future starter composition from archive.
        h=self.h[(pid,team)][-60:]
        if not h:return np.zeros(12)
        rates=np.array([x[0][stat] for x in h]);minutes=np.array([x[0]["min"] for x in h])
        share=np.array([x[0]["share_"+stat] for x in h])
        w=2**(-np.arange(len(h)-1,-1,-1)/15.)
        rate=float(np.dot(w,rates)/max(1,np.dot(w,minutes)))
        baseline_share=float(np.dot(w,share)/w.sum())
        mates=set(starters)-{pid}
        effects=[];counts=[];overlap=[]
        for mate in sorted(mates):
            mask=np.array([mate in x[1] for x in h],bool)
            on=w*mask;off=w*~mask
            # shrink toward no interaction when one condition is scarce
            onm=float(np.dot(on,minutes));offm=float(np.dot(off,minutes))
            onrate=(np.dot(on,rates)+180*rate)/(onm+180)
            offrate=(np.dot(off,rates)+180*rate)/(offm+180)
            effects.append(float(onrate-offrate));counts.append(float(min(on.sum(),off.sum())))
        for _,lineup in h:
            overlap.append(len(mates&lineup)/max(1,len(mates)))
        match=np.array(overlap,float);mw=w*match**4
        matched_rate=(np.dot(mw,rates)+180*rate)/(np.dot(mw,minutes)+180)
        matched_share=(np.dot(mw,share)+5*baseline_share)/(mw.sum()+5)
        ef=np.array(effects or [0.])
        return np.array([len(h),rate,baseline_share,matched_rate-rate,matched_share-baseline_share,
            np.dot(w,match)/w.sum(),max(overlap),ef.mean(),ef.min(),ef.max(),
            sum(counts),float(mw.sum())])
    def add(self,g):
        for side in ("home","away"):
            ps=[p for p in g["players"] if p["side"]==side and p["min"]>0]
            st={str(p["id"]) for p in ps if p["start"]}
            if len(st)!=5:continue
            totals={k:sum(p[k] for p in ps) for k in STATS.values()}
            for p in ps:
                d={**p,**{"share_"+k:p[k]/max(1,totals[k]) for k in totals}}
                self.h[(str(p["id"]),str(p["team"]))].append((d,st.copy()))
def self_test():
    it=Interactions()
    h=it.h[("p","1")]
    for i in range(20):
        p={"min":30,"pts":10 if i<10 else 25,"share_pts":.1 if i<10 else .25}
        h.append((p,{"p","a" if i<10 else "b","c","d","e"}))
    v=it.vector("p","1",["p","a","c","d","e"],"pts")
    z=it.vector("p","1",["p","b","c","d","e"],"pts")
    assert v[3]<z[3] and v[4]<z[4]
    assert len(it.vector("unknown","2",[],"pts"))==len(v)==12
    print("PASS: lineup identity contrast, shrinkage, team-specific history, cold start")
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--root",default=".");ap.add_argument("--out",default="nba_lineup_identity_report.json");ap.add_argument("--self-test",action="store_true");args=ap.parse_args();self_test()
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
    player=collections.defaultdict(list);teams=collections.defaultdict(list);it=Interactions()
    train={m:([],[],[]) for m in MARKETS};known=[]
    for day in sorted(set(events)|set(queries)):
        for g in queries[day]:
            for r in g["rows"]:
                own=r["team"];opp=g["away"] if own==g["home"] else g["home"]
                side="home" if own==g["home"] else "away"
                s=g.get("starters",{}).get(own,[]);o=g.get("starters",{}).get(opp,[])
                if len(s)!=5 or len(o)!=5 or r["id"] not in s:continue
                m=r["market"]
                f=features(player,teams,r["id"],own,opp,day,side,m)
                if f is None:continue
                r["base_x"]=np.r_[f,lineup_context(player,r["id"],s,o)]
                r["id_x"]=np.r_[r["base_x"],it.vector(r["id"],own,s,STATS[m])]
                known.append(r)
        for g in events[day]:
            if day>=CUT:continue
            st=collections.defaultdict(list)
            for p in g["players"]:
                if p["start"]:st[str(p["team"])].append(str(p["id"]))
            for p in g["players"]:
                if not p["start"] or p["min"]<=0:continue
                pid=str(p["id"]);own=str(p["team"]);side=p["side"];opp=str(g["away" if side=="home" else "home"]["id"])
                s,o=st[own],st[opp]
                if len(s)!=5 or len(o)!=5:continue
                for m,stat in STATS.items():
                    f=features(player,teams,pid,own,opp,day,side,m)
                    if f is None:continue
                    b=np.r_[f,lineup_context(player,pid,s,o)];a=np.r_[b,it.vector(pid,own,s,stat)]
                    # Dense exact thresholds for counts; points use a fixed
                    # stride plus the past mean neighborhood. No target outcome in k.
                    if m=="points":
                        center=round(np.mean([p0["pts"] for p0 in player[pid][-5:]]))
                        ks=sorted(set(range(6,46,3))|set(range(max(6,center-3),min(45,center+3)+1)))
                    else:ks=range(1,LIMITS[m]+1)
                    x,z,y=train[m]
                    for k in ks:x.append(np.r_[b,k]);z.append(np.r_[a,k]);y.append(int(p[stat]>=k))
        for g in events[day]:update(g,day,player,teams);it.add(g)
    rows=[r for g in tests for r in g["rows"]]
    for r in rows:r["composition"]=r["identity"]=r["identity_blend"]=r["p"]
    for m in MARKETS:
        x,z,y=(np.asarray(v) for v in train[m])
        b=HistGradientBoostingClassifier(**PARAMS,monotonic_cst=[0]*(x.shape[1]-1)+[-1]).fit(x,y)
        model=HistGradientBoostingClassifier(**PARAMS,monotonic_cst=[0]*(z.shape[1]-1)+[-1]).fit(z,y)
        rr=[r for r in known if r["market"]==m]
        print("IDENTITY_TRAIN",m,len(y),flush=True)
        if not rr:continue
        k=np.array([r["k"] for r in rr])
        p0=b.predict_proba(np.c_[np.stack([r["base_x"] for r in rr]),k])[:,1]
        p1=model.predict_proba(np.c_[np.stack([r["id_x"] for r in rr]),k])[:,1]
        for r,v,w in zip(rr,p0,p1):
            r["composition"]=float(v*r["pactive"]);r["identity"]=float(w*r["pactive"])
            r["identity_blend"]=(r["p"]+r["identity"])/2
    out={"status":"DIAGNOSTIC_ONLY","promotion_allowed":False,"coverage":{"known":len(known),"total":len(rows),**coverage},"results":{}}
    for k in ("composition","identity","identity_blend"):
        pairs=[]
        for g in tests:
            a=g["rows"];new=sorted(a,key=lambda r:(-r[k],-r["pactive"],r["player"].casefold(),MARKETS.index(r["market"])))[:4]
            pairs.append({"day":g["day"],"old":a[:4],"new":new})
        old=[r for g in pairs for r in g["old"]];new=[r for g in pairs for r in g["new"]]
        out["results"][k]={"old_top4":score(old),"new_top4":score(new,k),"known_baseline":score(known),
            "known_candidate":score(known,k),"fixed_old_card":score(old,k),"delta_hit_rate_ci95":bootstrap(pairs),
            "by_market":{m:{"base":score([r for r in known if r["market"]==m]),
                "candidate":score([r for r in known if r["market"]==m],k)} for m in MARKETS}}
    Path(args.out).write_text(json.dumps(out,indent=2));print("IDENTITY_RESULT",json.dumps(out),flush=True)
if __name__=="__main__":main()
