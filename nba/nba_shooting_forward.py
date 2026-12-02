#!/usr/bin/env python3
"""NBA lineup-conditioned shot opportunity distribution research.
Distinct from old resampled 3PA branch: learn complete discrete attempt
survival curves from pre-October data, with pretip five-man composition.
Exact original 3PM target stays fixed; other markets remain incumbent.
Historical starter labels train the model, test lineup evidence is frozen.
"""
import argparse,collections,json
from pathlib import Path
from datetime import datetime,timezone,timedelta
import os,hashlib
import numpy as np
from scipy.stats import betabinom
from sklearn.ensemble import HistGradientBoostingClassifier
from nba.nba_raw_distribution_lab import CUT,dayof,features,update,raw_test_games
from nba.nba_v4_backtest import load
from nba.nba_top4_independent_audit import read,MARKETS,MINIMUM,whole,finite,stamp,ET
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
def live_select(g):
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
        out.append({"id":key[0],"player":r["player"],"market":m,"k":k,"p":p,"cond":cond,
             "pactive":pactive,"mean":mean,"confirmed":r["starter_evidence"]=="CONFIRMED_STARTER",
             "contract":contract,
             "minutes":finite(r.get("minutes_mean")),"team":str(r["team_id"]),
             "p10":finite(r.get("p10")),"p90":finite(r.get("p90")),
             "fga":finite(r.get("fga_mean")),"three_attempts":finite(r.get("three_attempts_mean")),
             "role_change":(r.get("role_change") or {}).get("status")=="ROLE_CHANGE_CANDIDATE",
             "arch":(r.get("archetype") or {}).get("role_class","UNKNOWN"),
             "n_prior":finite(r.get("prior_history_n")),
             "minutes_r2":finite((r.get("uncertainty_audit") or {}).get("minutes_association_r2"))})
    return sorted(out,key=lambda r:(-r["p"],-r["pactive"],r["player"].casefold(),MARKETS.index(r["market"])))

def live_games(root):
    source=root/"docs/nba_v5_latest/latest.json"
    doc=read(source);now=datetime.now(timezone.utc);games=[]
    for g in doc.get("games",[]):
        tip=stamp(g["tipoff_utc"]);gen=stamp(g["forecast_at_utc"])
        if not gen<=now<tip-timedelta(minutes=10) or now-gen>timedelta(hours=4):continue
        if not g.get("home_id") or not g.get("away_id"):continue
        rows=live_select(g)
        if len(rows)<4:continue
        star=collections.defaultdict(set)
        for r in g["rows"]:
            if r.get("starter_evidence") in ("CONFIRMED_STARTER","EXPECTED_STARTER") and r.get("reported_status")!="OUT":
                star[str(r["team_id"])].add(str(r["player_id"]))
        games.append({"id":str(g["game_id"]),"asof":gen.astimezone(ET).date(),
             "day":tip.astimezone(ET).date().isoformat(),"tip":g["tipoff_utc"],
             "forecast":g["forecast_at_utc"],"home":str(g["home_id"]),"away":str(g["away_id"]),
             "starters":{k:sorted(v) for k,v in star.items()},"rows":rows,
             "source_sha256":hashlib.sha256(source.read_bytes()).hexdigest()})
    return games

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--root",default=".");ap.add_argument("--out",default="nba_shooting_forward_receipts.json");ap.add_argument("--self-test",action="store_true");args=ap.parse_args()
    self_test()
    if args.self_test:return
    root=Path(args.root)
    raw=load([root/"nba/data/nba_v4_games_2025_26.jsonl.gz",root/"nba/data/nba_v4_games_2026_27.jsonl"])
    tests=live_games(root)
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
    now=datetime.now(timezone.utc);receipts=[]
    for g in tests:
        if stamp(g["tip"])<=now+timedelta(minutes=5):continue
        rows=g["rows"]
        if not any(r["market"]=="three_pointers_made" and "x" in r for r in rows):continue
        def card(key):
            return sorted(rows,key=lambda r:(-r[key],-r["pactive"],r["player"].casefold(),MARKETS.index(r["market"])))[:4]
        def key(r):return [r["id"],r["market"],r["k"]]
        rec={"schema":"NBA_SHOOTING_FORWARD_V1","game_id":g["id"],"tipoff_utc":g["tip"],
             "source_forecast_utc":g["forecast"],"created_utc":now.isoformat(),
             "source_commit":os.environ.get("SOURCE_MAIN_SHA","UNKNOWN"),
             "research_commit":os.environ.get("GITHUB_SHA","UNKNOWN"),
             "source_sha256":g["source_sha256"],"home_id":g["home"],"away_id":g["away"],
             "training_cutoff":CUT.isoformat(),"research_only":True,
             "primary_candidate":"blend","rows":[{"player_id":r["id"],"player":r["player"],
               "team_id":r["team"],"market":r["market"],"target":r["k"],"p_active":r["pactive"],
               "confirmed_starter":r["confirmed"],"contract":r["contract"],"modeled":("x" in r),
               "incumbent":r["p"],"blend":r["blend"],"factorized":r["factorized"],"direct":r["direct"]}
               for r in rows],
             "cards":{k:[key(r) for r in card(k)] for k in ("p","blend","factorized","direct")}}
        receipts.append(rec)
    Path(args.out).write_text(json.dumps(receipts,indent=2,allow_nan=False))
    print("FORWARD_SHOOTING_RECEIPTS",len(receipts),"modeled_rows",sum(sum(r["modeled"] for r in g["rows"]) for g in receipts),flush=True)
if __name__=="__main__":main()
