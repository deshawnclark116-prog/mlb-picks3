"""Prospective combination of original, independently frozen model forecasts.

Decision timestamp is NOW, never inherited from component forecasts. Do not
construct retrospective "live" candidates for already started games.
Use equal blend and fixed market routing from prior chronological research.
Both components must match game, roster identity, cutoff, and stat support.
No new training, no sportsbook targets, no production changes.
"""
import argparse,collections,datetime as dt,hashlib,json,os
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np
from nba_world.data import MARKETS,stamp
from nba_world.distribution import own_target
from nba_world.multi_grade import load,SOURCES
from nba_world.prospective import now,get,parse_schedule
PROB_HEAD=("box","box","box","direct")
MEAN_HEAD=("direct","direct","direct","box")
MINIMUM=(6,3,2,1)
def combine(a,b,mode):
    if any(a[k]!=b[k] for k in ("player_id","team_id","market")):raise ValueError("row identity mismatch")
    x=np.asarray(a["conditional_reach_1_to_K"],float);y=np.asarray(b["conditional_reach_1_to_K"],float)
    if x.shape!=y.shape or x.ndim!=1 or len(x)==0:raise ValueError("support mismatch")
    for q in (x,y):
        if not np.all(np.isfinite(q)) or np.any(q<0) or np.any(q>1) or np.any(np.diff(q)>1e-8):raise ValueError("bad conditional survival")
    pa=float(a["p_active"]);pb=float(b["p_active"])
    if not 0<=pa<=1 or not 0<=pb<=1:raise ValueError("bad active probability")
    m=MARKETS.index(a["market"])
    if mode=="blend":
        p=(pa+pb)/2;unconditional=(x*pa+y*pb)/2
        projection=(a["projection"]+b["projection"])/2
        minutes=(a["conditional_minutes"]+b["conditional_minutes"])/2
    elif mode=="routed":
        q=(a,x,pa) if PROB_HEAD[m]=="box" else (b,y,pb)
        p=q[2];unconditional=q[1]*p
        projection=(a if MEAN_HEAD[m]=="box" else b)["projection"]
        minutes=q[0]["conditional_minutes"]
    else:raise ValueError("unknown arm")
    cond=unconditional/p if p>0 else np.zeros_like(x);k=own_target(projection)
    chance=float(unconditional[k-1]) if 0<k<=len(cond) else None
    # Original rows lack explicit history count. Requiring BOTH existing
    # candidate gates is intentionally conservative and can exclude some
    # otherwise qualifying combinations; no unverified eligibility added.
    candidate=bool(a["candidate"] and b["candidate"] and p>=.75 and k>=MINIMUM[m] and chance is not None)
    return {"player_id":a["player_id"],"name":a["name"],"team_id":a["team_id"],"market":a["market"],
        "projection":float(projection),"conditional_minutes":float(minutes),"p_active":float(p),
        "own_target":k,"own_target_probability":chance,"conditional_reach_1_to_K":cond.tolist(),"candidate":candidate,
        "component_targets":{"box":a["own_target"],"direct":b["own_target"]},
        "component_candidate_gates":{"box":a["candidate"],"direct":b["candidate"]}}
def run(root,fetch=get,clock=now):
    docs=load(root);out={m:[] for m in ("blend","routed")};skipped={};schedule={}
    for gid in sorted(set(docs["box"])&set(docs["direct"])):
        a,b=docs["box"][gid],docs["direct"][gid];tip=stamp(a["tipoff_utc"]);t=clock()
        if tip!=stamp(b["tipoff_utc"]) or a["history_cutoff_exclusive"]!=b["history_cutoff_exclusive"]:
            skipped[gid]="component cutoff or tip mismatch";continue
        if max(stamp(a["forecast_at_utc"]),stamp(b["forecast_at_utc"]))>t or t>=tip-dt.timedelta(minutes=5):
            skipped[gid]="already started or too close to tip";continue
        if abs((stamp(a["forecast_at_utc"])-stamp(b["forecast_at_utc"])).total_seconds())>1800:
            skipped[gid]="component capture gap exceeds 30 minutes";continue
        r1={(r["player_id"],r["market"]):r for r in a["rows"]};r2={(r["player_id"],r["market"]):r for r in b["rows"]}
        if set(r1)!=set(r2):skipped[gid]="different component roster coverage";continue
        try:
            arms={mode:[combine(r1[k],r2[k],mode) for k in sorted(r1)] for mode in out}
            day=tip.astimezone(ZoneInfo("America/New_York")).strftime("%Y%m%d")
            body,receipt=fetch("scoreboard?dates="+day+"&limit=100")
            current=parse_schedule(body,stamp(receipt["observed_at"]))
            match=next((g for g in current if g["game_id"]==gid),None);t=clock()
            if match is None or stamp(match["date"])!=tip or t>=tip-dt.timedelta(minutes=5):
                skipped[gid]="fresh pretip source failed";continue
        except Exception as e:skipped[gid]=str(e);continue
        for mode,rows in arms.items():
            chosen=sorted([r for r in rows if r["candidate"]],key=lambda r:(-r["own_target_probability"],r["player_id"],r["market"]))
            for j,r in enumerate(chosen,1):r["rank"]=j
            out[mode].append({"game_id":gid,"tipoff_utc":tip.isoformat(),"forecast_at_utc":t.isoformat(),
                "home":a["home"],"away":a["away"],"history_cutoff_exclusive":a["history_cutoff_exclusive"],
                "component_forecast_times":{"box":a["forecast_at_utc"],"direct":b["forecast_at_utc"]},
                "schedule_recheck":receipt,"starter_certification":"UNVERIFIED","rows":rows})
    return out,skipped
def main():
    p=argparse.ArgumentParser();p.add_argument("--root",required=True);p.add_argument("--out",required=True);a=p.parse_args()
    path=Path(a.out);path.mkdir(parents=True,exist_ok=True);arms,skips=run(a.root);report={}
    for mode,games in arms.items():
        result={"schema":"NBA_WORLD_PROSPECTIVE_FIRST_V1","model":"WORLD_"+mode.upper()+"_V1","research_only":True,
            "production_changed":False,"created_at":now().isoformat(),"git_commit":os.getenv("GITHUB_SHA"),"run_id":os.getenv("GITHUB_RUN_ID"),
            "component_sha256":{k:SOURCES[k][1] for k in ("box","direct")},"games":games,"skipped":skips,
            "limits":["components are earlier frozen roster-only forecasts; no fresh injury or starter update",
                "combined decision timestamp is later than components; not backdated",
                "both original candidate gates required; more conservative than standalone season replay",
                "model own targets not book lines; no production recommendation"]}
        f=path/(mode+".json");f.write_text(json.dumps(result,indent=2,allow_nan=False))
        report[mode]={"games":len(games),"rows":sum(len(g["rows"]) for g in games),
            "candidates":sum(r["candidate"] for g in games for r in g["rows"]),
            "sha256":hashlib.sha256(f.read_bytes()).hexdigest(),"skipped":skips}
    print("HYBRID_PROSPECTIVE_RECEIPT",json.dumps(report),flush=True)
if __name__=="__main__":main()
