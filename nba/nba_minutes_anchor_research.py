"""V5-anchored minimum-perturbation regulation minutes diagnostic."""
import argparse,collections,json
from pathlib import Path
import numpy as np
from nba.nba_cps_roster_research import sample_roster
from nba.nba_rotation_scenario_evidence import seed_for
from nba.nba_hierarchical_rotation_research import load_games,EVAL_START

def anchored(active,prior,elasticity):
    a=np.asarray(active,bool);m=np.asarray(prior,float);e=np.asarray(elasticity,float)
    lo=np.full((len(a),1),-200.);hi=np.full((len(a),1),200.)
    for _ in range(55):
        mid=(lo+hi)/2
        v=a*np.clip(m+mid*e,.05,48)
        under=v.sum(axis=1,keepdims=True)<240
        lo=np.where(under,mid,lo);hi=np.where(under,hi,mid)
    v=a*np.clip(m+hi*e,.05,48)
    if not np.allclose(v.sum(axis=1),240,atol=1e-7,rtol=0):raise ValueError("budget")
    return v

def run(archive,grades):
    games=load_games(archive,grades);rows=[];teams_count=0;coverage=[]
    for stamp,tip,g,f,_ in games:
        if f is None or stamp<EVAL_START:continue
        teams=collections.defaultdict(dict)
        for r in g["rows"]:
            if r.get("market")=="points" and r.get("mean_basis")=="CONDITIONAL_ON_PLAYING":teams[str(r["team_id"])][str(r["player_id"])]=r
        final={(str(r["player_id"]),r["market"]):r for r in f["rows"]}
        for tid,team in teams.items():
            items=sorted(team.items());prior=np.array([float(r["minutes_mean"]) for _,r in items]);p=[float(r["p_active"]) for _,r in items]
            if np.any(~np.isfinite(prior)) or np.any(prior<0):raise ValueError("bad prior")
            rank=np.argsort(np.argsort(-prior));elasticity=np.where(rank<5,.50,np.where(rank<8,1.8,.35))
            c=sample_roster(p,seed_for(g["game_id"],tid))
            if c is None or not c["passes_half_pp"]:raise ValueError("CPS")
            active,w=c["active"],c["weights"];v=anchored(active,prior,elasticity);teams_count+=1
            actual_total=sum(float(final[pid,"points"]["minutes_actual"]) for pid,_ in items if final[pid,"points"]["played"])
            coverage.append({"actual_candidate_minutes":actual_total,"v5_expected_minutes":float(np.asarray(p)@prior),"v5_conditional_sum":float(prior.sum())})
            for j,(pid,r) in enumerate(items):
                gr=final[pid,"points"]
                if not gr["played"]:continue
                denom=w@active[:,j]
                if denom<=0:raise ValueError("missing conditional")
                est=float(w@v[:,j]/denom);actual=float(gr["minutes_actual"])
                rows.append((float(prior[j]),est,actual,int(rank[j]),tip.date().isoformat()))
    def report(r):
        a=np.array([x[:3] for x in r]);return {"n":len(r),"V5_MAE":float(np.mean(abs(a[:,0]-a[:,2]))),"anchored_MAE":float(np.mean(abs(a[:,1]-a[:,2]))),"mean_delta":float(np.mean(a[:,1]-a[:,0]))}
    if teams_count!=388 or len(rows)!=4053:raise ValueError("cohort changed")
    return {"team_rosters":teams_count,"overall":report(rows),"by_role":{name:report([x for x in rows if fn(x[3])]) for name,fn in (("top5",lambda r:r<5),("6to8",lambda r:5<=r<8),("9plus",lambda r:r>=8))},
            "candidate_roster_coverage":{"actual_minutes_mean":float(np.mean([x["actual_candidate_minutes"] for x in coverage])),"actual_minutes_min":min(x["actual_candidate_minutes"] for x in coverage),"actual_minutes_below_235":sum(x["actual_candidate_minutes"]<235 for x in coverage),"v5_expected_minutes_mean":float(np.mean([x["v5_expected_minutes"] for x in coverage])),"v5_conditional_minutes_mean":float(np.mean([x["v5_conditional_sum"] for x in coverage]))},"regulation_only":True,"weighted_conditional_minutes":True,"no_promotion":True}
def main():
    p=argparse.ArgumentParser();p.add_argument("--archive",required=True);p.add_argument("--grades",required=True);p.add_argument("--out",required=True)
    a=p.parse_args();r=run(a.archive,a.grades);Path(a.out).write_text(json.dumps(r,indent=2));print("NBA_MINUTE_ANCHOR",json.dumps(r,sort_keys=True))
if __name__=="__main__":main()
