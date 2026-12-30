"""Read-only, horizon-aware audit of archived NHL shot probabilities.
Five thresholds share one player-game outcome; horizons share it too.
Uncertainty clusters whole games. Game-date analysis is withheld without
a separately verified date mapping. No serving or promotion changes.
"""
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

def frozen_game_dates(root):
    mapping={}
    for path in sorted(root.glob("*.json")):
        d=json.loads(path.read_text())
        for p in d.get("predictions",[]):
            g=str(p["game_id"])
            value=(p.get("game_date"),p.get("scheduled_start"))
            if not all(value): continue
            if g in mapping and mapping[g]!=value: raise ValueError("conflicting game schedule metadata "+g)
            mapping[g]=value
    return mapping

def audit(doc, game_dates=None):
    game_dates=game_dates or {}
    if doc.get("schema")!="NHL_V2_PROSPECTIVE_SHOT_PROBABILITY_GRADE_V1":
        raise ValueError("wrong archive schema")
    clusters=defaultdict(list)
    for r in doc["predicted_vs_actual"]:
        clusters[(str(r["game_id"]),str(r["player_id"]),r["source_horizon"])].append(r)
    if len(clusters)!=doc["firstseen_independent_player_forecasts"]:
        raise ValueError("horizon forecast count mismatch")
    missing, valid, seen=0,[],defaultdict(dict)
    for (g,p,h),rows in clusters.items():
        if len(rows)!=5 or {x["milestone_shots"] for x in rows}!=set(range(1,6)):
            raise ValueError("duplicate or incomplete milestone distribution")
        scores=[r for r in rows if r["result"] in ("HIT","MISS")]
        if not scores:
            missing+=1
            seen[(g,p)][h]=None
            continue
        if len(scores)!=5 or len({r["actual_sog"] for r in scores})!=1:
            raise ValueError("inconsistent final outcome within forecast")
        actual=scores[0]["actual_sog"]
        if not isinstance(actual,(int,float)) or not math.isfinite(actual) or actual<0:
            raise ValueError("invalid final shots")
        probs=[float(r["probability_pre_tip"]) for r in sorted(rows,key=lambda x:x["milestone_shots"])]
        if any(not math.isfinite(v) or not 0<=v<=1 for v in probs) or any(q>p for p,q in zip(probs,probs[1:])):
            raise ValueError("invalid nested probabilities")
        brier,logloss=[],[]
        for r in scores:
            event=actual>=r["milestone_shots"]
            if event != (r["result"]=="HIT"):
                raise ValueError("grade inconsistent with frozen threshold")
            prob=float(r["probability_pre_tip"])
            brier.append((prob-int(event))**2)
            assigned=prob if event else 1-prob
            logloss.append(-math.log(assigned) if assigned>0 else None)
        row={"game_id":g,"player_id":p,"horizon":h,"actual":actual,
             "brier":sum(brier)/5,"logloss":sum(logloss)/5 if None not in logloss else None}
        valid.append(row)
        seen[(g,p)][h]=row
    if 5*len(valid)!=doc["verified_milestone_outcomes"] or 5*missing!=doc["unverified_milestone_outcomes"]:
        raise ValueError("outcome accounting mismatch")
    for outcomes in seen.values():
        actuals={x["actual"] for x in outcomes.values() if x is not None}
        if len(actuals)>1:
            raise ValueError("conflicting actual shots across horizons")
    def stats(rows,metric):
        if not rows or any(r[metric] is None for r in rows):
            return {"mean":None,"game_cluster_se":None}
        n=len(rows); m=sum(r[metric] for r in rows)/n
        groups=defaultdict(float)
        for r in rows: groups[r["game_id"]]+=r[metric]-m
        G=len(groups)
        se=math.sqrt(G/(G-1)*sum(v*v for v in groups.values()))/n if G>1 else None
        result={"mean":m,"game_cluster_se":se,"games":G,"player_game_horizon_rows":n}
        if all(r["game_id"] in game_dates for r in rows):
            dates=defaultdict(float)
            for r in rows: dates[game_dates[r["game_id"]][0]]+=r[metric]-m
            D=len(dates)
            result["game_date_clusters"]=D
            result["game_date_cluster_se"]=math.sqrt(D/(D-1)*sum(v*v for v in dates.values()))/n if D>1 else None
        return result
    horizons={}
    for h in sorted({k[2] for k in clusters}):
        rr=[r for r in valid if r["horizon"]==h]
        horizons[h]={"verified_player_games":len(rr),"unverified_player_games":sum(k[2]==h for k,v in clusters.items() if not any(x["result"] in ("HIT","MISS") for x in v)),
                     "brier":stats(rr,"brier"),"logloss":stats(rr,"logloss")}
    paired=[]
    pair_states=Counter()
    paired_by_game=Counter()
    for (g,p),v in seen.items():
        if "T24H" in v and "T90" in v:
            pair_states[("VERIFIED" if v["T24H"] else "MISSING") + "_" +
                        ("VERIFIED" if v["T90"] else "MISSING")] += 1
            paired_by_game[g] += 1
        if v.get("T24H") and v.get("T90"):
            x,y=v["T24H"],v["T90"]
            paired.append({"game_id":g,"brier":y["brier"]-x["brier"],
                           "logloss":None if x["logloss"] is None or y["logloss"] is None else y["logloss"]-x["logloss"]})
    game_set={g for g,p in seen}
    def distribution(gs):
        date=Counter();window=Counter()
        for g in gs:
            if g not in game_dates: continue
            day,start=game_dates[g]
            hour=datetime.fromisoformat(start.replace("Z","+00:00")).astimezone(ZoneInfo("America/New_York")).hour
            date[day]+=1; window["before_6pm" if hour<18 else "6_to_before_9pm" if hour<21 else "9pm_or_later"]+=1
        return {"covered_games":sum(date.values()),"dates":dict(date),"ET_start_windows":dict(window)}
    return {"game_date_selection":{"all_games":distribution(game_set),"paired_games":distribution(paired_by_game),
                 "scope":"Frozen archive schedule fields, not independently sourced national broadcast or back-to-back status."},
            "schema":"NHL_HORIZON_CLUSTER_DIAGNOSTIC_V1","status":"RESEARCH_ONLY_NO_PROMOTION",
            "source_asof":doc["graded_at_utc"],"milestone_rows":doc["original_milestone_predictions"],
            "player_game_horizon_clusters":len(clusters),"unique_player_games":len(seen),
            "distinct_verified_player_games":sum(any(x is not None for x in v.values()) for v in seen.values()),
            "distinct_unverified_player_games":sum(all(x is None for x in v.values()) for v in seen.values()),
            "player_games_with_multiple_horizons":sum(len(v)>1 for v in seen.values()),
            "paired_horizon_verification_states":dict(pair_states),
            "paired_game_counts":dict(paired_by_game),
            "distinct_archive_games":len({g for g,p in seen}),
            "horizons":horizons,"paired_T90_minus_T24H":{"n":len(paired),"brier":stats(paired,"brier"),"logloss":stats(paired,"logloss")},
            "uncertainty":"Game-cluster sandwich SE over per-player-game five-threshold mean loss, horizon-specific; no independence assumed across thresholds. Game-date cluster uncertainty reported when the original frozen archive supplies complete game-date mapping."}

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--input",type=Path,default=Path("docs/nhl_v2_probability_forward_grade.json"));p.add_argument("--out",type=Path,default=Path("docs/nhl_clustered_probability_audit.json"));p.add_argument("--source-originals",type=Path);a=p.parse_args()
    result=audit(json.loads(a.input.read_text()),frozen_game_dates(a.source_originals) if a.source_originals else None)
    a.out.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(json.dumps(result,indent=2))
