"""First actual pre-puckdrop shadow of the mean-matched NB SOG count shape.
The original V2 distributions are frozen at source; shadow may be delayed
relative to the original but is never post-start. No market odds or team ML.
"""
import argparse,collections,datetime as dt,hashlib,json,math,sys,urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo
UTC=dt.timezone.utc
MODEL_REF="17bf98d0c52faf949a051b9bc52b3251848caa77"
COHORT="NHL_SOG_NB_FROZEN_ORIGINAL_PRETIP_JAN01"
PARAMS={"count_support":[0,1,2,3,4,"5+"],"arms":["V2","mean_matched_NB"],"training_horizon":"T24H","calendar_embargo_days":2,"shape_bounds":[.5,80],"max_age_hours":{"T24H":26,"T90":3},"rungs":[.5,1.5,2.5,3.5,4.5]}
def utc(s):
    x=dt.datetime.fromisoformat(s.replace("Z","+00:00"))
    if x.tzinfo is None:raise ValueError("naive time")
    return x.astimezone(UTC)
def now():return dt.datetime.now(UTC)
def canonical(x):return json.dumps(x,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def sha(b):return hashlib.sha256(b).hexdigest()
def decode_schedule(doc,day):
    days=[x for x in doc["gameWeek"] if x["date"]==day]
    if len(days)!=1:raise ValueError("missing official schedule date")
    out={}
    for g in days[0]["games"]:
        gid=str(g["id"]);start=utc(g["startTimeUTC"])
        if gid in out or start.astimezone(ZoneInfo("America/New_York")).date().isoformat()!=day:raise ValueError("schedule identity")
        out[gid]={"tip":start,"pre":g["gameState"] in ("FUT","PRE"),"status":g["gameState"],"schedule_state":g.get("gameScheduleState")}
    return out
def legal(r,s,t):
    h=r["original_forecast_horizon"]
    if h not in PARAMS["max_age_hours"] or not s["pre"] or s["schedule_state"] not in ("OK",None):return False
    tip=utc(r["scheduled_start"]);gen=utc(r["original_source_generated_at"]);cut=utc(r["original_source_cutoff_at"]);cap=utc(r["captured_at_utc"])
    return tip==s["tip"] and gen<=cut<tip and gen<=cap<=t<tip-dt.timedelta(minutes=2) and cap<tip and t-cap<=dt.timedelta(hours=PARAMS["max_age_hours"][h])
def run(a):
    t=now();out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    m={"cohort":COHORT,"checked_at_utc":t.isoformat(),"status":"BLOCKED_NO_INPUTS","scheduled_games":None,"emitted":[],"existing":[],"states":{},"production_changed":False}
    try:
        day=t.astimezone(ZoneInfo("America/New_York")).date().isoformat()
        url="https://api-web.nhle.com/v1/schedule/"+day
        with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"PropEdgeShadowSchedule/1.0"}),timeout=25) as f:b=f.read()
        sched=decode_schedule(json.loads(b),day);m.update(scheduled_games=len(sched),schedule_sha256=sha(b))
        groups=collections.defaultdict(list);seen=set()
        live_dir=Path(a.source)/"docs/nhl_v2_probability_firstseen"
        if not live_dir.is_dir():raise ValueError("source archive missing")
        for f in sorted(live_dir.glob("*.json")):
            raw=f.read_bytes();d=json.loads(raw)
            for r in d.get("predictions",[]):
                key=str(r["game_id"]),str(r["player_id"]),r["original_forecast_horizon"]
                if key in seen:raise ValueError("duplicate source original")
                seen.add(key)
                if key[0] in sched and legal(r,sched[key[0]],t):
                    groups[key[0],key[2]].append((r,sha(raw)))
        for gid,s in sched.items():m["states"][gid]="AWAITING_ORIGINAL" if s["pre"] else "NOT_PREGAME"
        ready=[]
        ledger=Path(a.ledger)
        for (gid,h),rr in groups.items():
            key=gid+"-"+h
            fp=ledger/(key+".json");cf=ledger.parent/"confirmations"/(key+".json")
            if fp.exists():
                old=json.loads(fp.read_text())
                if old["tipoff_utc"]!=sched[gid]["tip"].isoformat():m["states"][key]="SCHEDULE_REVISION_REQUIRED";continue
                if not cf.exists():m["states"][key]="PERSISTENCE_UNVERIFIED";continue
                p=json.loads(cf.read_text())
                if p.get("receipt_sha256")!=sha(fp.read_bytes()) or not p.get("persisted_before_tip"):m["states"][key]="PERSISTENCE_UNVERIFIED";continue
                m["existing"].append(key);m["states"][gid]="ALREADY_CAPTURED";continue
            ready.append((gid,h,rr))
        if ready:
            sys.path.insert(0,str(Path(a.model).resolve()))
            from nhl.nhl_sog_count_research import read,pmf,nb_means,nb_prob,survival
            import numpy as np
            from scipy.optimize import minimize_scalar
            from scipy.stats import nbinom
            root=Path(a.model)/"docs";history,_,_=read(root/"nhl_v2_probability_forward_grade.json",root/"nhl_v2_probability_firstseen")
            shapes={}
            for gid,h,rr in ready:
                cut=min((min(utc(r["original_source_generated_at"]),utc(r["captured_at_utc"]))-dt.timedelta(days=2)).date() for r,_ in rr)
                tr=[r for r in history if r["h"]=="T24H" and r["day"]<=cut]
                if len(tr)<300:m["states"][gid+"-"+h]="BLOCKED_TRAIN_SHORT";continue
                if cut not in shapes:
                    target=np.array([r["base_mean"] for r in tr]);labels=np.array([r["cap"] for r in tr])
                    def objective(logshape):
                        sh=np.exp(logshape);mu=nb_means(target,sh);p=sh/(sh+mu)
                        q=np.where(labels==5,nbinom.sf(4,sh,p),nbinom.pmf(labels,sh,p))
                        return float(-np.log(np.maximum(q,1e-8)).mean())
                    shapes[cut]=float(np.exp(minimize_scalar(objective,bounds=(math.log(.5),math.log(80)),method="bounded",options={"maxiter":18}).x))
                sh=shapes[cut];probs=[np.array([r["original_model_p_ge"][str(k)] for k in range(1,6)],float) for r,_ in rr]
                if any(not np.isfinite(p).all() or (p<0).any() or (p>1).any() for p in probs):raise ValueError("bad source probability")
                for p in probs:pmf(p)
                means=nb_means([sum(p) for p in probs],sh)
                rows=[]
                for (r,fh),p,mu in zip(rr,probs,means):
                    nb=survival(nb_prob(mu,sh))
                    rows.append({"player_id":str(r["player_id"]),"source_file_sha256":fh,"source_generated_at_utc":r["original_source_generated_at"],"source_captured_at_utc":r["captured_at_utc"],"rungs":[{"line":k+.5,"V2_p_over":float(p[k]),"NB_p_over":float(nb[k])} for k in range(5)]})
                capture=now()
                if not all(legal(r,sched[gid],capture) for r,_ in rr):m["states"][gid+"-"+h]="STALE_OR_LATE_AFTER_FIT";continue
                key=gid+"-"+h;receipt=dict(cohort=COHORT,game_id=gid,horizon=h,tipoff_utc=sched[gid]["tip"].isoformat(),generated_at_utc=capture.isoformat(),training_cutoff_date=cut.isoformat(),training_rows=len(tr),shape=sh,policy=PARAMS,policy_sha256=sha(canonical(PARAMS)),model_git_sha=MODEL_REF,source_git_sha=a.source_sha,schedule_sha256=sha(b),rows=rows,market_price_status="UNAVAILABLE_NO_AUTHORIZED_QUOTE",decision_time_market_probability=None,closing_market_probability=None,vig=None,not_production=True,not_bets=True)
                dest=out/"receipts"/(key+".json");dest.parent.mkdir(parents=True,exist_ok=True)
                with dest.open("xb") as f:f.write(canonical(receipt)+b"\n")
                m["emitted"].append(key);m["states"][gid]="ACTIVE_EMITTED"
        if m["emitted"]:m["status"]="ACTIVE_EMITTED"
        elif not sched:m["status"]="OFF_SLATE"
        elif m["existing"] and all(v in ("ALREADY_CAPTURED","NOT_PREGAME") for v in m["states"].values()):m["status"]="ACTIVE_ALREADY_CAPTURED"
        elif not any(s["pre"] for s in sched.values()):m["status"]="BLOCKED_MISSED_WINDOW"
        else:m["status"]="BLOCKED_NO_INPUTS"
    except Exception as e:m.update(status="BLOCKED_SOURCE_OR_VALIDATION",error=type(e).__name__+": "+str(e)[:400])
    (out/"manifest.json").write_bytes(canonical(m)+b"\n");print("NHL_SOG_LIVE_SHADOW",json.dumps(m,sort_keys=True))
    return 0 if m["status"] in ("ACTIVE_EMITTED","ACTIVE_ALREADY_CAPTURED","OFF_SLATE") else 2
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for k in ("source","model","ledger","out","source-sha"):p.add_argument("--"+k,required=True)
    raise SystemExit(run(p.parse_args()))
