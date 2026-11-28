"""Simultaneous WORLD research forecast cohort, frozen heads and shared inputs.

Use the original direct checkpoint (verified bytes) and reproduce the
predeclared box head on its original chronological training split.
Each arm consumes identical raw history, roster snapshot and injury snapshot.
A game is frozen only after all arms finish and one common pretip check.
"""
import argparse,concurrent.futures,datetime as dt,hashlib,json,os
from pathlib import Path
from zoneinfo import ZoneInfo
import joblib,numpy as np,sklearn
from nba_world.data import read,teams,date,stamp,MARKETS
from nba_world.distribution import RoleState,RANGES,own_target
from nba_world.action_lab import inputs
from nba_world.actions import ActionHistory
from nba_world.prospective import now,get,source_schedule,roster,parse_schedule,train_locked
from nba_world.direct_prospective import DirectAdapter
from nba_world.refresh import refresh
from nba_world.injury import capture,annotate
from nba_world.hybrid_prospective import combine
from nba_world.out_context import SHA
MODES=("box","direct","blend","routed")
MINIMUM=(6,3,2,1)
def base_rows(arm,features,ids,owner,rosters,h):
    pa,mn,mu=arm.predict(features)
    surv=arm.survivals(features) if hasattr(arm,"survivals") else None
    rows=[]
    for i,pid in enumerate(ids):
        t=owner[pid]
        for j,m in enumerate(MARKETS):
            v=float(mu[i,j]);k=own_target(v)
            cond=surv[j][i].tolist() if surv is not None else [arm.p(j,v,z) for z in RANGES[j]]
            q=np.asarray(cond)
            if np.any(~np.isfinite(q)) or np.any(q<0) or np.any(q>1) or np.any(np.diff(q)>1e-8):
                raise ValueError("invalid survival")
            p=float(pa[i]);chance=float(q[k-1]*p) if 0<k<=len(q) else None
            n=len(h.players.get(pid,[]))
            rows.append({"player_id":pid,"name":rosters[t][pid]["name"],"team_id":t,"market":m,
              "projection":v,"conditional_minutes":float(mn[i]),"p_active":p,"own_target":k,
              "own_target_probability":chance,"conditional_reach_1_to_K":cond,"prior_history_n":n,
              "candidate":bool(chance is not None and k>=MINIMUM[j] and p>=.75 and n>=5)})
    return rows
def rank(rows):
    for j,r in enumerate(sorted([r for r in rows if r["candidate"]],
                   key=lambda r:(-r["own_target_probability"],r["player_id"],r["market"])),1):
        r["rank"]=j
    # Explicit threshold coverage; no additional target chosen.
    for r in rows:
        r["research_qualified_65"]=bool(r["candidate"] and r["own_target_probability"]>=.65)
    return rows
def cohort(games,schedule,rosters,receipts,box,direct,injury,existing):
    out={m:[] for m in MODES};skip={};action=ActionHistory({})
    for g in schedule:
        gid=g["game_id"];tip=stamp(g["date"]);ts=teams(g);observed=now()
        if gid in existing:skip[gid]="first cohort already preserved";continue
        if observed>=tip-dt.timedelta(minutes=5):skip[gid]="too close or started";continue
        if any(t not in rosters for t in ts):skip[gid]="roster missing";continue
        rr={t:list(rosters[t]) for t in ts}
        if set(rr[ts[0]])&set(rr[ts[1]]):skip[gid]="ambiguous roster";continue
        cutoff=observed.date()-dt.timedelta(days=1)
        h=RoleState()
        for old in games:
            if date(old)>=cutoff:break
            h.add(old)
        x=inputs(g,h,action,rr);ids=list(x)
        if not ids:skip[gid]="no named players";continue
        features=[{"f":x[p][0]} for p in ids];owner={p:t for t in ts for p in rr[t]}
        br=base_rows(box,features,ids,owner,rosters,h);dr=base_rows(direct,features,ids,owner,rosters,h)
        result={"box":br,"direct":dr}
        for m in ("blend","routed"):
            z=[]
            for a,b in zip(br,dr):
                r=combine(a,b,m);j=MARKETS.index(r["market"])
                # Identical candidate rule across all arms, not intersection
                # of different component targets. Actual history is known here.
                r["prior_history_n"]=a["prior_history_n"]
                r["candidate"]=bool(r["own_target_probability"] is not None and r["own_target"]>=MINIMUM[j]
                   and r["p_active"]>=.75 and r["prior_history_n"]>=5)
                z.append(r)
            result[m]=z
        try:
            day=tip.astimezone(ZoneInfo("America/New_York")).strftime("%Y%m%d")
            body,receipt=get("scoreboard?dates="+day+"&limit=100")
            current=parse_schedule(body,stamp(receipt["observed_at"]))
            match=next((z for z in current if z["game_id"]==gid),None);frozen=now()
            if match is None or stamp(match["date"])!=tip or frozen>=tip-dt.timedelta(minutes=5):
                skip[gid]="final pretip check failed";continue
            if frozen.date()!=observed.date():skip[gid]="UTC cutoff changed during inference";continue
            if any(stamp(receipts[t]["observed_at"])>frozen for t in ts):raise ValueError("late roster")
        except Exception as e:skip[gid]=str(e);continue
        for m,rows in result.items():
            rec={"game_id":gid,"tipoff_utc":tip.isoformat(),"forecast_at_utc":frozen.isoformat(),
               "home":g["home"],"away":g["away"],"history_cutoff_exclusive":cutoff.isoformat(),
               "roster_receipts":{t:receipts[t] for t in ts},"schedule_recheck":receipt,
               "starter_certification":"UNVERIFIED","rows":rank(rows)}
            annotate(rec,injury);out[m].append(rec)
    return out,skip
def main():
    p=argparse.ArgumentParser();p.add_argument("--games",action="append",required=True)
    p.add_argument("--checkpoint",required=True);p.add_argument("--box-checkpoint",required=True)
    p.add_argument("--out",required=True);p.add_argument("--ledger",required=True);a=p.parse_args()
    path=Path(a.checkpoint);raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=SHA:raise ValueError("direct checkpoint hash")
    d=joblib.load(path)
    if d["schema"]!="NBA_WORLD_DISTRIBUTION_CHECKPOINT_V1" or d["sklearn_version"]!=sklearn.__version__:raise ValueError("checkpoint version")
    games=read(a.games);boxpath=Path(a.box_checkpoint)
    # Box head uses the original 2025-26 only history (expanded histories
    # would alter role features and silently change the original model).
    boxgames=read([x for x in a.games if "nba_v4_games_2025_26" in x or "nba_v4_games_2026_27" in x])
    box,tr,ca=train_locked(boxgames)
    joblib.dump({"schema":"NBA_WORLD_BOX_CHECKPOINT_V1","sklearn_version":sklearn.__version__,
       "train_rows":tr,"cal_rows":ca,"arm":box,"source_hashes":{x:hashlib.sha256(Path(x).read_bytes()).hexdigest()
         for x in a.games if "nba_v4_games_2025_26" in x or "nba_v4_games_2026_27" in x}},boxpath,compress=3)
    # Shared history is a new prospective comparison; prior box-only arm
    # used a shorter historical window during live inference. Do not
    # claim exact reproduction of that arm's earlier output.
    games,ha=refresh(games,now().date()-dt.timedelta(days=1))
    schedule,sr=source_schedule();ids=sorted({t for g in schedule for t in teams(g)})
    rosters={};receipts={};errors={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        fut={pool.submit(roster,t):t for t in ids}
        for f in concurrent.futures.as_completed(fut):
            try:t,r,s=f.result();rosters[t]=r;receipts[t]=s
            except Exception as e:errors[fut[f]]=str(e)
    try:injury=capture()
    except Exception as e:injury={"error":str(e),"observations":[],"quarantined":[]}
    root=Path(a.ledger);existing={p.stem for p in root.glob("*/first/*.json")}
    arms,skip=cohort(games,schedule,rosters,receipts,box,DirectAdapter(d["fitted"]),injury,existing)
    path=Path(a.out);path.mkdir(parents=True,exist_ok=True)
    provenance={"created_at":now().isoformat(),"git_commit":os.getenv("GITHUB_SHA"),"run_id":os.getenv("GITHUB_RUN_ID"),
      "direct_checkpoint_sha256":SHA,"box_checkpoint_sha256":hashlib.sha256(boxpath.read_bytes()).hexdigest(),
      "box_train_rows":tr,"box_calibration_rows":ca,"schedule_receipt":sr,"roster_errors":errors,
      "recent_history_refresh":ha,"research_only":True,"production_changed":False}
    summary={}
    for m,gs in arms.items():
        result={"schema":"NBA_WORLD_PROSPECTIVE_FIRST_V1","model":"WORLD_SYNCHRONOUS_"+m.upper()+"_V1",
                **provenance,"games":gs,"skipped":skip,
                "limits":["same extended history inputs for all four arms; box inference differs from original short history",
                "not certified starting lineups","no sportsbook target claims"]}
        f=path/(m+".json");f.write_text(json.dumps(result,indent=2,allow_nan=False))
        summary[m]={"games":len(gs),"rows":sum(len(g["rows"]) for g in gs),
            "candidates":sum(r["candidate"] for g in gs for r in g["rows"]),
            "qualified_65":sum(r["research_qualified_65"] for g in gs for r in g["rows"]),
            "sha256":hashlib.sha256(f.read_bytes()).hexdigest()}
    # Preserve each game atomically as one bundle with all four arms.
    for gs in zip(*(arms[m] for m in MODES)):
        gid=gs[0]["game_id"]
        if len({g["game_id"] for g in gs})!=1 or len({g["forecast_at_utc"] for g in gs})!=1:raise ValueError("cohort alignment")
        folder=root/"cohort_v1"/"first";folder.mkdir(parents=True,exist_ok=True)
        f=folder/(gid+".json")
        payload={"schema":"NBA_WORLD_SYNCHRONOUS_GAME_V1",**provenance,"game_id":gid,"arms":dict(zip(MODES,gs))}
        with f.open("x") as fh:json.dump(payload,fh,indent=2,allow_nan=False)
    print("SYNCHRONOUS_RECEIPT",json.dumps({"arms":summary,"skipped":skip,"roster_errors":errors}),flush=True)
if __name__=="__main__":main()
