#!/usr/bin/env python3
"""Independent hierarchical NBA rotation-share challenger, research only.

Common first-seen candidate roster and availability; deliberately does not
consume incumbent predicted minutes, projected stats, or distribution.
Reconstructs from earlier finalized games with a conservative 48h lag.
Historical reconstruction is not independently timestamped prospective proof.
"""
from __future__ import annotations
import argparse, collections, datetime as dt, gzip, hashlib, json, math, random
from pathlib import Path
from nba.nba_v5_original_audit import original_probability

VERSION="NBA_HIERARCHICAL_ROTATION_SHARE_NB_A"
MARKETS=("points","rebounds","assists","three_pointers_made")
PRIORS={"points":.48,"rebounds":.18,"assists":.115,"three_pointers_made":.046}
DISPERSION={"points":8.,"rebounds":6.,"assists":5.,"three_pointers_made":3.}
EVAL_START=dt.datetime(2026,12,1,tzinfo=dt.timezone.utc)
LAG=dt.timedelta(hours=48)
PROTOCOL={"prospective_only_for_promotion":True,"primary":"full_intent_logloss_at_incumbent_frozen_threshold",
          "secondary":["brier","played_mae","played_minutes_mae"],"cluster":"game_date",
          "minimum_final_games":150,"minimum_distinct_game_dates":30,"fixed_bootstrap_draws":2000,
          "promotion_ci_upper_must_be_below_zero":True,"no_peeking":True,
          "low_threshold_promotion_hold":True}

def utc(x):
    v=dt.datetime.fromisoformat(str(x).replace("Z","+00:00"))
    if v.tzinfo is None:raise ValueError("naive timestamp")
    return v.astimezone(dt.timezone.utc)

def role_prior(row):
    ev=str(row.get("starter_evidence") or "").upper()
    return 31. if ev=="CONFIRMED_STARTER" else 15.

def allocate(weights,caps,budget=240.):
    """Capped proportional allocation of unconditional regulation minutes."""
    if len(weights)!=len(caps) or sum(caps)<budget-1e-8:return None
    if any(w<0 or c<0 for w,c in zip(weights,caps)):raise ValueError("negative allocation input")
    if any(w==0 and c>0 for w,c in zip(weights,caps)):raise ValueError("zero weight with capacity")
    lo,hi=0.,1.
    while sum(min(c,w*hi) for w,c in zip(weights,caps))<budget-1e-8:
        hi*=2
        if hi>1e9:return None
    for _ in range(70):
        mid=(lo+hi)/2
        if sum(min(c,w*mid) for w,c in zip(weights,caps))<budget:lo=mid
        else:hi=mid
    output=[min(c,w*hi) for w,c in zip(weights,caps)]
    if abs(sum(output)-budget)>1e-6:raise ValueError("allocation conservation")
    return output

def survival(mean,shape,k):
    if k<=0:return 1.
    if mean<=0:return 0.
    p=shape/(shape+mean)
    pmf=p**shape
    total=pmf
    for x in range(1,k):
        pmf*=((x-1+shape)/x)*(1-p)
        total+=pmf
    return min(1.,max(0.,1-total))

def historical_minutes(history,row):
    recent=history[-12:]
    # Hierarchical shrinkage on the same-team played role; no current final roster.
    wt=[.87**(len(recent)-1-i) for i in range(len(recent))]
    prior=role_prior(row)
    return max(1.,min(48.,(2.*prior+sum(w*r["minutes"] for w,r in zip(wt,recent)))/(2.+sum(wt))))

def rate(history,market):
    recent=history[-12:]
    wt=[.87**(len(recent)-1-i) for i in range(len(recent))]
    exposure=60.; count=60.*PRIORS[market]
    for w,r in zip(wt,recent):
        if market in r["stats"]:
            exposure+=w*r["minutes"];count+=w*r["stats"][market]
    return count/exposure

def minute_features(history,row,roster):
    h=history[-12:]
    def avg(k):
        x=h[-k:]
        return sum(r["minutes"] for r in x)/len(x) if x else role_prior(row)
    a=avg(12)
    sd=math.sqrt(sum((r["minutes"]-a)**2 for r in h)/len(h)) if h else 8.
    ev=str(row.get("starter_evidence") or "").upper()
    return [float(row["p_active"]),float(ev=="CONFIRMED_STARTER"),float(ev=="CONFIRMED_NONSTARTER"),
            len(h),avg(3),avg(8),a,sd,h[-1]["minutes"] if h else role_prior(row),
            sum(float(r["p_active"]) for r in roster.values()),
            sum(str(r.get("starter_evidence") or "").upper()=="CONFIRMED_STARTER" for r in roster.values()),
            rate(h,"points"),rate(h,"rebounds"),rate(h,"assists")]

def training_examples(g,final,history):
    teams=collections.defaultdict(dict);src={}
    for r in g["rows"]:
        if r.get("mean_basis")=="CONDITIONAL_ON_PLAYING" and r.get("market")=="points":
            tid,pid=str(r["team_id"]),str(r["player_id"])
            teams[tid][pid]=r;src[pid]=r
    out=[]
    for f in final["rows"]:
        if f["market"]!="points" or f.get("played") is not True:continue
        pid=str(f["player_id"]);r=src.get(pid)
        if r is None:continue
        m=float(f["minutes_actual"])
        if not math.isfinite(m) or m<=0:continue
        tid=str(r["team_id"])
        out.append((minute_features(history.get((tid,pid),[]),r,teams[tid]),min(48.,m)))
    return out

def fit_minutes(examples):
    if len(examples)<500:raise ValueError("INSUFFICIENT_PRIOR_TRAINING_PLAYERS")
    from sklearn.ensemble import HistGradientBoostingRegressor
    model=HistGradientBoostingRegressor(max_iter=85,max_leaf_nodes=12,min_samples_leaf=35,
        learning_rate=.05,l2_regularization=20.,random_state=20261231)
    model.fit([x[0] for x in examples],[x[1] for x in examples])
    return model

def preview(game,history,minute_model=None,scenario=False,shooting_history=None):
    rows=[r for r in game["rows"] if r.get("mean_basis")=="CONDITIONAL_ON_PLAYING" and r.get("market") in MARKETS]
    by_team=collections.defaultdict(dict)
    seen=set()
    for r in rows:
        pid,tid=str(r["player_id"]),str(r["team_id"])
        key=(pid,r["market"])
        if key in seen:raise ValueError("duplicate original row")
        seen.add(key)
        p=float(r["p_active"])
        if not math.isfinite(p) or not 0<=p<=1:raise ValueError("invalid p_active")
        prior=by_team[tid].get(pid)
        if prior is not None and abs(float(prior["p_active"])-p)>1e-9:raise ValueError("market availability conflict")
        by_team[tid][pid]=r
    if len(by_team)!=2:return None,"NOT_TWO_TEAM_CANDIDATE_ROSTER"
    projections={}
    for tid,players in by_team.items():
        items=sorted(players.items())
        prior=[historical_minutes(history.get((tid,pid),[]),r) for pid,r in items] if minute_model is None else [max(1.,min(48.,float(x))) for x in minute_model.predict([minute_features(history.get((tid,pid),[]),r,players) for pid,r in items])]
        probs=[float(r["p_active"]) for _,r in items]
        if scenario:
            from nba.nba_rotation_scenario_evidence import scenario_allocations,seed_for
            sim=scenario_allocations(prior,probs,seed_for(game["game_id"],tid))
            if sim is None:return None,"NO_VALID_ACTIVE_SCENARIO"
            allocation=sim["minutes"].mean(axis=0)
            shots=None
            if shooting_history is not None:
                import numpy as np
                from nba.nba_shot_opportunity_research import shooting_draws
                rng=np.random.default_rng(seed_for(game["game_id"],tid)+1)
                budgets=shooting_history.budgets(tid,rng,len(sim["minutes"]))
                shots=shooting_draws(sim["minutes"],budgets,[shooting_history.player_params(tid,pid) for pid,_ in items],seed_for(game["game_id"],tid)+2)
        else:
            allocation=allocate([m*p for m,p in zip(prior,probs)],[48*p for p in probs])
            if allocation is None:return None,"INSUFFICIENT_FROZEN_ROSTER_CAPACITY"
        for ix,((pid,r),m,p,a) in enumerate(zip(items,prior,probs,allocation)):
            if scenario:
                active_minutes=sim["minutes"][sim["active"][:,ix],ix]
                scenario_fallback=not len(active_minutes)
                if scenario_fallback:active_minutes=[m]
                conditional=float(sum(active_minutes)/len(active_minutes))
            else:conditional=a/p if p>0 else m
            for market in MARKETS:
                projections[(pid,market)]={"minutes_mean":conditional,"expected_regulation_minutes":a,
                    "p_active":p,"raw_mean":conditional*rate(history.get((tid,pid),[]),market),
                    "unallocated_minutes":m,"stat_rate":rate(history.get((tid,pid),[]),market)}
                if scenario:projections[(pid,market)].update({"scenario_minutes":active_minutes,"scenario_fallback":scenario_fallback,
                    "scenario_accepted":sim["accepted"],"scenario_requested":sim["requested"],"scenario_max_marginal_drift":sim["max_marginal_drift"]})
                if scenario and shots is not None and market in ("points","three_pointers_made"):
                    ss=shots[market][shots["active"][:,ix],ix]
                    if len(ss):
                        projections[(pid,market)].update({"shooting_samples":ss,"raw_mean":float(ss.mean())})
                        if market=="three_pointers_made":
                            from nba.nba_three_hybrid_diagnostics import mixture_pmf
                            projections[(pid,market)]["three_pmf"]=mixture_pmf(shots["attempts"][shots["active"][:,ix],ix,1],shots["alpha"][ix,1],shots["beta"][ix,1])
    return {key:projections[key] for key in seen},None

def load_games(archive,grades):
    out=[];seen=set()
    for f in sorted(Path(archive).glob("*.json.gz")):
        raw=f.read_bytes();doc=json.loads(gzip.decompress(raw))
        for g in doc.get("games",[]):
            gid=str(g["game_id"])
            if gid in seen:raise ValueError("duplicate immutable game")
            seen.add(gid)
            stamp=utc(g["forecast_at_utc"]);tip=utc(g["tipoff_utc"])
            if stamp>=tip:raise ValueError("after-tip archive")
            fp=Path(grades)/(gid+".json")
            final=json.loads(fp.read_text()) if fp.exists() else None
            if final is not None and (str(final["game_id"])!=gid or final.get("kind")!="first" or utc(final["forecast_at_utc"])!=stamp):
                raise ValueError("grade identity mismatch")
            out.append((stamp,tip,g,final,hashlib.sha256(raw).hexdigest()))
    return sorted(out,key=lambda x:(x[0],str(x[2]["game_id"])))

def history_update(g,final,history):
    src={(str(r["player_id"]),r["market"]):r for r in g["rows"] if r.get("mean_basis")=="CONDITIONAL_ON_PLAYING"}
    by={}
    for r in final["rows"]:
        key=(str(r["player_id"]),r["market"])
        rr=src.get(key)
        if rr is None:raise ValueError("grade key not in original")
        if r["market"] not in MARKETS or r.get("played") is not True:continue
        minutes=float(r["minutes_actual"]);actual=float(r["actual"])
        if not math.isfinite(minutes) or not math.isfinite(actual) or minutes<0 or actual<0:raise ValueError("invalid actual")
        if minutes==0:continue
        k=(str(rr["team_id"]),key[0])
        box=by.setdefault(k,{"minutes":minutes,"stats":{}})
        if abs(box["minutes"]-minutes)>1e-7:raise ValueError("inconsistent final minutes")
        box["stats"][key[1]]=actual
    for k,x in by.items():history[k].append(x)

def loss(p,y):
    p=min(1-1e-6,max(1e-6,p))
    return -math.log(p if y else 1-p)

def summary(rows):
    if not rows:return {"n":0}
    played=[r for r in rows if r["played"]]
    probability=[r for r in rows if r["threshold"] is not None]
    def avg(vals):return sum(vals)/len(vals) if vals else None
    out={"n":len(rows),"played":len(played),"probability_n":len(probability),
         "nonpositive_or_unavailable_incumbent_threshold":len(rows)-len(probability)}
    for arm in ("incumbent","challenger"):
        out[arm]={"mae_played":avg([abs(r[arm+"_mean"]-r["actual"]) for r in played]),
            "brier":avg([(r[arm+"_p"]-r["hit"])**2 for r in probability]),
            "logloss":avg([loss(r[arm+"_p"],r["hit"]) for r in probability]),
            "minutes_mae_played":avg([abs(r[arm+"_minutes"]-r["minutes_actual"]) for r in played if r.get(arm+"_minutes") is not None])}
    out["diagnostic_ablation"]={
        "unallocated_minutes_mae":avg([abs(r["unallocated_minutes"]-r["minutes_actual"]) for r in played]),
        "unallocated_minutes_rate_mae":avg([abs(r["unallocated_mean"]-r["actual"]) for r in played]),
        "independent_rate_at_incumbent_minutes_mae":avg([abs(r["inc_minutes_rate_mean"]-r["actual"]) for r in played if r["inc_minutes_rate_mean"] is not None]),
        "incumbent_minutes_rate_logloss":avg([loss(r["inc_minutes_rate_p"],r["hit"]) for r in probability if r["inc_minutes_rate_p"] is not None]),
        "diagnostic_only_not_independent_challenger":True}
    blocks=collections.defaultdict(lambda:[0.,0])
    for r in probability:
        b=blocks[r["date"]];b[0]+=loss(r["challenger_p"],r["hit"])-loss(r["incumbent_p"],r["hit"]);b[1]+=1
    if len(blocks)>=12:
        rng=random.Random(20261231);v=list(blocks.values());n=len(v);samples=[]
        for _ in range(PROTOCOL["fixed_bootstrap_draws"]):
            draw=[v[rng.randrange(n)] for _ in range(n)]
            samples.append(sum(x[0] for x in draw)/sum(x[1] for x in draw))
        samples.sort();out["date_cluster_logloss_delta_95"]=[samples[49],samples[1949]]
    out["game_dates"]=len(blocks)
    return out

def points_diagnostics(rows,shot_opportunity=False):
    from nba.nba_rotation_scenario_evidence import calibrated_slope
    p=[r for r in rows if r["market"]=="points" and r["threshold"] is not None]
    played=[r for r in rows if r["market"]=="points" and r["played"] and r.get("point_crps") is not None]
    def avg(xs):return sum(xs)/len(xs) if xs else None
    out={"probability_rows":len(p),"played_crps_rows":len(played),"same_mean_dispersion_arms_not_tuned":not shot_opportunity,
        "incumbent_conditional_mean_substitution_is_diagnostic_not_causal_decomposition":True}
    for arm in ("incumbent","challenger","nb_shape4","nb_shape16","incumbent_mean_nb_shape8"):
        vals=[r["point_probs"][arm] for r in p]
        out[arm]={"logloss":avg([loss(x,r["hit"]) for x,r in zip(vals,p)]),
                  "calibration":calibrated_slope(vals,[r["hit"] for r in p]) if p else None,
                  "played_crps":avg([r["point_crps"][arm] for r in played])}
    return out

def run(archive,grades,learned=False,scenario=False,shot_games=None):
    games=load_games(archive,grades)
    shooting_history=None
    if shot_games:
        if not scenario or not learned:raise ValueError("shooting ablation requires learned active scenarios")
        from nba.nba_v4_backtest import load
        from nba.nba_shot_opportunity_research import ShootingHistory
        shooting_history=ShootingHistory(load(shot_games))
    history=collections.defaultdict(list);i=0;rows=[];counts=collections.Counter();unmatched=collections.Counter()
    examples=[];minute_model=None;scenario_games=[]
    past=sorted([x for x in games if x[3] is not None],key=lambda x:x[1])
    for stamp,tip,g,final,sha in games:
        while i<len(past) and past[i][1]+LAG<=stamp:
            history_update(past[i][2],past[i][3],history);i+=1
        if final is None:continue
        if stamp<EVAL_START:
            if learned and tip+LAG<=EVAL_START:examples.extend(training_examples(g,final,history))
            continue
        if learned and minute_model is None:minute_model=fit_minutes(examples)
        counts["candidate_games"]+=1
        src={(str(r["player_id"]),r["market"]):r for r in g["rows"] if r.get("mean_basis")=="CONDITIONAL_ON_PLAYING" and r.get("market") in MARKETS}
        counts["candidate_core_rows"]+=len(src)
        if shooting_history is not None:shooting_history.advance(stamp)
        forecast,reason=preview(g,history,minute_model,scenario,shooting_history)
        if forecast is None:
            unmatched[reason]+=len(src);counts["candidate_games_unpaired"]+=1;continue
        finals={(str(r["player_id"]),r["market"]):r for r in final["rows"] if r["market"] in MARKETS}
        if set(src)!=set(finals) or set(src)!=set(forecast):raise ValueError("common key missing")
        counts["paired_games"]+=1
        if scenario:
            scenario_games.append({"game":str(g["game_id"]),"min_acceptance":min(z["scenario_accepted"]/z["scenario_requested"] for z in forecast.values()),
               "max_marginal_drift":max(z["scenario_max_marginal_drift"] for z in forecast.values()),"fallback_rows":sum(z["scenario_fallback"] for z in forecast.values())})
        for key,r in src.items():
            f=finals[key];z=forecast[key]
            if abs(float(r["mean"])-float(f["projection"]))>0.00011:raise ValueError("original projection mismatch")
            played=f["played"]
            if type(played) is not bool:raise ValueError("invalid participation")
            actual=float(f["actual"]) if played else None
            old,reason=original_probability(r)
            threshold=old["whole_projection"] if old else None
            from nba.nba_rotation_scenario_evidence import mixture_probability,count_crps,crps_cdf
            means=[float(m)*z["stat_rate"] for m in z["scenario_minutes"]] if scenario else [z["raw_mean"]]
            p=(z["p_active"]*mixture_probability(means,DISPERSION[key[1]],threshold)) if threshold is not None else None
            shot_samples=z.get("shooting_samples")
            if shot_samples is not None:
                from nba.nba_shot_opportunity_research import sample_probability,sample_crps
                if threshold is not None:p=z["p_active"]*sample_probability(shot_samples,threshold)
                counts["shot_opportunity_rows"]+=1
            im=r.get("minutes_mean")
            ir_mean=float(im)*z["stat_rate"] if im is not None else None
            ir_p=(z["p_active"]*survival(ir_mean,DISPERSION[key[1]],threshold)) if threshold is not None and ir_mean is not None else None
            point_probs=None;point_crps=None
            if key[1]=="points":
                if threshold is not None:
                    point_probs={"incumbent":old["probability_including_dnp"],"challenger":p,
                        "nb_shape4":z["p_active"]*mixture_probability(means,4.,threshold),
                        "nb_shape16":z["p_active"]*mixture_probability(means,16.,threshold),
                        "incumbent_mean_nb_shape8":z["p_active"]*mixture_probability([float(r["mean"])],8.,threshold)}
                cdf=(r.get("cdf_lattice") or {}).get("cdf")
                if played and isinstance(cdf,list) and cdf and all(isinstance(x,(int,float)) and math.isfinite(x) and 0<=x<=1 for x in cdf) and all(a<=b+1e-7 for a,b in zip(cdf,cdf[1:])):
                    point_crps={"incumbent":crps_cdf(cdf,actual),"challenger":count_crps(means,8.,actual),
                        "nb_shape4":count_crps(means,4.,actual),"nb_shape16":count_crps(means,16.,actual),
                        "incumbent_mean_nb_shape8":count_crps([float(r["mean"])],8.,actual)}
                    if shot_samples is not None:point_crps["challenger"]=sample_crps(shot_samples,actual)
            three_diag=None
            if key[1]=="three_pointers_made" and shot_games:
                from nba.nba_three_hybrid_diagnostics import row_diagnostics
                if "three_pmf" not in z:raise ValueError("missing 3PM opportunity distribution")
                three_diag=row_diagnostics(r,z,threshold,played,actual,old["probability_including_dnp"] if old else None,p)
            rows.append({"three_diag":three_diag,"point_probs":point_probs,"point_crps":point_crps,"unallocated_minutes":z["unallocated_minutes"],"unallocated_mean":z["unallocated_minutes"]*z["stat_rate"],
                "inc_minutes_rate_mean":ir_mean,"inc_minutes_rate_p":ir_p,"game":str(g["game_id"]),"date":tip.date().isoformat(),"player":key[0],"market":key[1],
                "played":played,"actual":actual,"minutes_actual":float(f["minutes_actual"]) if played else None,
                "threshold":threshold,"hit":int(played and actual>=threshold) if threshold is not None else None,
                "incumbent_p":old["probability_including_dnp"] if old else None,"challenger_p":p,
                "incumbent_mean":float(r["mean"]),"challenger_mean":z["raw_mean"],
                "incumbent_minutes":r.get("minutes_mean"),"challenger_minutes":z["minutes_mean"]})
    if counts["candidate_core_rows"]!=len(rows)+sum(unmatched.values()):raise ValueError("row conservation")
    from nba.nba_three_hybrid_diagnostics import summarize as three_summary
    return {"three_pointers_hybrid_diagnostics":three_summary(rows) if shot_games else None,"version":VERSION+("_LEARNED_MINUTES" if learned else "")+("_ACTIVE_SCENARIO" if scenario else "")+("_SHOT_OPPORTUNITY" if shot_games else ""),"training_examples":len(examples),"production_changed":False,"promotion_eligible":False,"historical_reconstruction":True,
            "availability_shared_with_frozen_incumbent":True,"history_grade_availability_not_contemporaneously_proven":True,
            "history_lag_hours":48,"protocol":PROTOCOL,"shot_opportunity_diagnostic_only":bool(shot_games),"points_diagnostics":points_diagnostics(rows,bool(shot_games)),
            "scenario_diagnostics":({"games":len(scenario_games),"draws_per_team":256,"min_accepted_fraction":min(x["min_acceptance"] for x in scenario_games),"max_marginal_drift":max(x["max_marginal_drift"] for x in scenario_games),"fallback_rows":sum(x["fallback_rows"] for x in scenario_games),"independent_availability_no_ot_or_game_script":True,"probability_uses_frozen_p_active_and_conditional_valid_draws":True} if scenario_games else None),"counts":dict(counts),"unmatched_rows":dict(unmatched),
            "markets":{m:summary([r for r in rows if r["market"]==m]) for m in MARKETS},
            "pooled_probability_diagnostic_not_promotion_metric":summary(rows)}
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--archive-first",required=True);p.add_argument("--grades-first",required=True);p.add_argument("--out",required=True);p.add_argument("--learned",action="store_true");p.add_argument("--scenario",action="store_true");p.add_argument("--shot-games",action="append")
    a=p.parse_args();r=run(a.archive_first,a.grades_first,a.learned,a.scenario,a.shot_games)
    Path(a.out).write_text(json.dumps(r,indent=2,allow_nan=False)+"\n")
    print("NBA_HIERARCHICAL_ROTATION_REAL_REPLAY",json.dumps(r,sort_keys=True))
if __name__=="__main__":main()
