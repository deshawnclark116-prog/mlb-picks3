"""Weighted CPS scenario scoring on the identical frozen cohort.
No OT, blowout, lineup usage or matchup features. Isolate availability correction.
"""
import argparse,collections,hashlib,json,math
from pathlib import Path
import numpy as np
from scipy.special import betainc
from scipy.stats import betabinom
from nba.nba_hierarchical_rotation_research import (
    load_games,EVAL_START,LAG,history_update,training_examples,fit_minutes,minute_features,rate,MARKETS,DISPERSION,summary)
from nba.nba_v5_original_audit import original_probability
from nba.nba_rotation_scenario_evidence import seed_for,crps_cdf
from nba.nba_cps_roster_research import sample_roster
from nba.nba_shot_opportunity_research import ShootingHistory,shooting_draws
from nba.nba_v4_backtest import load

def weighted_bb(attempts,weights,alpha,beta):
    hist=np.bincount(attempts,weights=weights);p=np.zeros(len(hist))
    for k in np.flatnonzero(hist):p[:k+1]+=hist[k]*betabinom.pmf(np.arange(k+1),int(k),alpha,beta)
    return p/p.sum()

def allocate_states(active,prior):
    w=active*np.asarray(prior)[None,:];caps=active*48.
    lo=np.zeros((len(w),1));hi=np.full((len(w),1),48./min(prior))
    for _ in range(45):
        mid=(lo+hi)/2;under=np.minimum(caps,w*mid).sum(axis=1,keepdims=True)<240
        lo=np.where(under,mid,lo);hi=np.where(under,hi,mid)
    m=np.minimum(caps,w*hi)
    if not np.allclose(m.sum(axis=1),240,atol=1e-7,rtol=0):raise ValueError("budget")
    return m

def forecast(game,history,model,shoot,role=None):
    teams=collections.defaultdict(dict)
    for r in game["rows"]:
        if r.get("mean_basis")=="CONDITIONAL_ON_PLAYING" and r["market"] in MARKETS:
            teams[str(r["team_id"])][str(r["player_id"])]=r
    projections={};stats=[]
    for tid,team in teams.items():
        items=sorted(team.items());p=np.array([float(r["p_active"]) for _,r in items])
        prior=np.clip(model.predict([minute_features(history.get((tid,pid),[]),r,team) for pid,r in items]),1,48)
        seed=seed_for(game["game_id"],tid);c=sample_roster(p,seed)
        if c is None or not c["passes_half_pp"]:raise ValueError("CPS marginal gate failed")
        active=c["active"];w=c["weights"];m=allocate_states(active,prior)
        rng=np.random.default_rng(seed+1);b=shoot.budgets(tid,rng,len(m))
        s=shooting_draws(m,b,[shoot.player_params(tid,pid) for pid,_ in items],seed+2,replicates=1,role_multipliers=role.multipliers(tid,[pid for pid,_ in items],active) if role is not None else None)
        stats.append({k:c[k] for k in ("raw_drift","weighted_drift","effective_sample_size")})
        for j,(pid,r) in enumerate(items):
            mask=active[:,j];mass=w[mask].sum()
            if mass<=0:
                # Zero participation still needs a numerical diagnostic. Never
                # pretend these cases are valid conditional simulated counts.
                projections[pid]={"no_conditional":True,"p":p[j],"prior":prior[j]};continue
            weights=w[mask]/mass;mins=m[mask,j]
            pmfs={"points":np.bincount(s["points"][mask,j],weights=weights),
                  "three_pointers_made":weighted_bb(s["attempts"][mask,j,1],weights,s["alpha"][j,1],s["beta"][j,1])}
            projections[pid]={"p":p[j],"prior":prior[j],"minutes":float(weights@mins),
                "weights":weights,"mins":mins,"pmfs":pmfs}
    return projections,stats

def run(archive,grades,shot_games,lineup=False,rows_out=None):
    games=load_games(archive,grades);box_games=load(shot_games);shoot=ShootingHistory(box_games)
    role=None;role_fit=None
    if lineup:
        from nba.nba_lineup_role_research import RoleHistory
        role=RoleHistory(box_games);role.advance(EVAL_START,train=True);role_fit=role.freeze()
    h=collections.defaultdict(list);past=sorted([x for x in games if x[3] is not None],key=lambda x:x[1])
    i=0;examples=[];model=None;rows=[];stats=[];no_cond=0;played_missing=0
    for stamp,tip,g,final,_ in games:
        while i<len(past) and past[i][1]+LAG<=stamp:history_update(past[i][2],past[i][3],h);i+=1
        if final is None:continue
        if stamp<EVAL_START:
            if tip+LAG<=EVAL_START:examples.extend(training_examples(g,final,h))
            continue
        if model is None:model=fit_minutes(examples)
        shoot.advance(stamp)
        if role is not None:role.advance(stamp)
        z,st=forecast(g,h,model,shoot,role);stats+=st
        src={(str(r["player_id"]),r["market"]):r for r in g["rows"] if r.get("mean_basis")=="CONDITIONAL_ON_PLAYING" and r["market"] in MARKETS}
        finals={(str(r["player_id"]),r["market"]):r for r in final["rows"] if r["market"] in MARKETS}
        if set(src)!=set(finals):raise ValueError("unmatched key")
        for key,r in src.items():
            f=finals[key];pid,market=key;a=z[pid];old,_=original_probability(r);k=old["whole_projection"] if old else None
            played=f["played"];y=float(f["actual"]) if played else None
            rt=rate(h.get((str(r["team_id"]),pid),[]),market)
            if a.get("no_conditional"):
                no_cond+=1;played_missing+=int(played)
                # Explicit fallback, preserve row parity, count it separately.
                mins=a["prior"];mu=mins*rt;prob=float(1-betainc(DISPERSION[market],k,DISPERSION[market]/(DISPERSION[market]+mu))) if k else None
                cdf=betainc(DISPERSION[market],np.arange(128)+1,DISPERSION[market]/(DISPERSION[market]+mu))
            else:
                mins=a["minutes"];w=a["weights"]
                if market in a["pmfs"]:
                    pmf=a["pmfs"][market];pmf=pmf/pmf.sum();cdf=np.cumsum(pmf)
                    mu=float(pmf@np.arange(len(pmf)));prob=float(pmf[k:].sum()) if k else None
                else:
                    mu=mins*rt;shape=DISPERSION[market];pr=shape/(shape+a["mins"]*rt)
                    prob=float(w@(1-betainc(shape,k,pr))) if k else None
                    cdf=None  # this ablation reports only proper threshold scores on NB arms
            inc_cdf=(r.get("cdf_lattice") or {}).get("cdf")
            inc_crps=crps_cdf(inc_cdf,y) if played and inc_cdf else None
            candidate_crps=crps_cdf(cdf,y) if played and cdf is not None else None
            rows.append({"player":pid,"game":g["game_id"],"date":tip.date().isoformat(),"market":market,"played":played,"actual":y,"threshold":k,
              "hit":int(played and y>=k) if k else None,"incumbent_p":old["probability_including_dnp"] if old else None,
              "challenger_p":a["p"]*prob if k else None,"challenger_mean":mu,"incumbent_mean":float(r["mean"]),
              "challenger_minutes":mins,"incumbent_minutes":r.get("minutes_mean"),"minutes_actual":float(f["minutes_actual"]) if played else None,
              "unallocated_minutes":a["prior"],"unallocated_mean":a["prior"]*rt,"inc_minutes_rate_mean":None,"inc_minutes_rate_p":None,
              "inc_crps":inc_crps,"candidate_crps":candidate_crps})
    if len(rows)!=21392 or len(stats)!=388:raise ValueError("frozen cohort changed")
    out={}
    for market in MARKETS:
        rr=[r for r in rows if r["market"]==market];result=summary(rr)
        valid=[r for r in rr if r["inc_crps"] is not None and r["candidate_crps"] is not None]
        result["crps"]={"n":len(valid),"incumbent":float(np.mean([r["inc_crps"] for r in valid])) if valid else None,"challenger":float(np.mean([r["candidate_crps"] for r in valid])) if valid else None}
        out[market]=result
    from nba.nba_three_hybrid_diagnostics import binned_murphy
    three=[r for r in rows if r["market"]=="three_pointers_made" and r["threshold"] is not None]
    if rows_out:
        Path(rows_out).write_text(json.dumps([{k:r[k] for k in ("game","player","market","date","threshold","hit","challenger_p")} for r in rows if r["threshold"] is not None],allow_nan=False))
    return {"three_prob_diagnostics":binned_murphy([r["challenger_p"] for r in three],[r["hit"] for r in three]),"lineup_role":role_fit,"markets":out,"no_conditional_fallback_rows":no_cond,"played_fallback_rows":played_missing,
        "weighted_max_drift":max(x["weighted_drift"] for x in stats),"min_ess":min(x["effective_sample_size"] for x in stats),
        "rows":len(rows),"production_changed":False,"promotion_eligible":False,"historical_reconstruction":True,
        "points_empirical_3pm_analytic_rebounds_assists_nb":True,"no_OT_or_game_script":True}
def main():
    p=argparse.ArgumentParser();p.add_argument("--archive",required=True);p.add_argument("--grades",required=True);p.add_argument("--shot-games",action="append",required=True);p.add_argument("--out",required=True);p.add_argument("--lineup",action="store_true");p.add_argument("--rows-out")
    a=p.parse_args();r=run(a.archive,a.grades,a.shot_games,a.lineup,a.rows_out)
    Path(a.out).write_text(json.dumps(r,indent=2,allow_nan=False)+"\n")
    print("NBA_CPS_SCORE_REPLAY",json.dumps(r,sort_keys=True))
if __name__=="__main__":main()
