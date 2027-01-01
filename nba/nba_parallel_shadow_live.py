"""Operational shadow launcher, isolated from the NBA published board.
One first eligible *fresh latest-publication* receipt per scheduled game.
This is NOT the original-first-seen cohort, and no sportsbook quotes are assumed.
Only pretip, exact-event, published ready snapshots can enter the ledger.
"""
from __future__ import annotations
import argparse,datetime as dt,hashlib,json,re,sys,urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

UTC=dt.timezone.utc
ET=ZoneInfo("America/New_York")
COHORT="NBA_FACTOR_RANK_V1_LATEST_FRESH_20270101"
TRAIN_REF="e7cab5cc58f3b7471000f3dbb42d085830c1ff04"
SOURCE_URL="https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
POLICIES={"raw":[0.,0.,0.],"uncertainty":[.5,0.,0.],"uncertainty_overlap":[.5,.025,.01]}
RANK_PARAMS={"version":"NBA_FACTOR_RANK_V1_FROZEN_JAN01","rules":POLICIES,"top_k":4,"eligibility":"frozen four-core research gate","max_source_age_minutes":30,"cohort":COHORT}
def utc(s):
    x=dt.datetime.fromisoformat(s.replace("Z","+00:00"))
    if x.tzinfo is None:raise ValueError("naive time")
    return x.astimezone(UTC)
def now():return dt.datetime.now(UTC)
def canonical(x):return json.dumps(x,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def sha(x):return hashlib.sha256(x).hexdigest()
def file_json(path):
    b=Path(path).read_bytes();return json.loads(b),sha(b)
def schedule(payload,day):
    if not isinstance(payload.get("events"),list) or not payload.get("leagues"):raise ValueError("invalid independent NBA schedule")
    out={}
    for e in payload["events"]:
        c,=e["competitions"];gid=str(e["id"]);tip=utc(c["date"]);st=c["status"]["type"]
        if not gid.isdigit() or gid in out or str(c["id"])!=gid:raise ValueError("ambiguous game identity")
        if tip.astimezone(ET).date()!=day:raise ValueError("schedule date mismatch")
        label=str(st.get("name","")).upper()
        o={"tipoff_utc":tip.isoformat(),"state":str(st["state"]),"status":label,"postponed":any(z in label for z in ("POSTPON","CANCEL","SUSPEND"))}
        out[gid]=o
    return out
def fetch_schedule(t):
    day=t.astimezone(ET).date();url=SOURCE_URL+"?dates="+day.strftime("%Y%m%d")+"&limit=100"
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"PropEdgeShadowSchedule/1.0"}),timeout=25) as response:raw=response.read()
    return schedule(json.loads(raw),day),sha(raw),url
def classify(g,ready,event,t):
    if event["postponed"] or event["state"]!="pre":return "NOT_PREGAME"
    tip=utc(event["tipoff_utc"])
    if tip<=t:return "MISSED_DEADLINE"
    if g is None or ready is None:return "NO_SOURCE_INPUT"
    stamp=utc(g["forecast_at_utc"])
    if utc(g["tipoff_utc"])!=tip or utc(ready["tipoff_utc"])!=tip:return "SCHEDULE_REVISION_REQUIRED"
    if not ready.get("ready") or ready.get("errors") or utc(ready["forecast_at_utc"])!=stamp:return "SOURCE_NOT_READY"
    if stamp>t or stamp>=tip:return "INVALID_SOURCE_TIMESTAMP"
    if t-stamp>dt.timedelta(minutes=30):return "STALE_FEED"
    if tip-t<dt.timedelta(minutes=2):return "TOO_CLOSE_TO_TIP"
    return "ELIGIBLE"
def health(events,emitted,existing,states):
    if emitted:return "ACTIVE_EMITTED"
    if not events:return "OFF_SLATE"
    if existing and all(v in ("ALREADY_CAPTURED","NOT_PREGAME") for v in states.values()) and len(existing)==sum(not e["postponed"] for e in events.values()):return "ACTIVE_ALREADY_CAPTURED"
    if all(e["postponed"] for e in events.values()):return "SLATE_POSTPONED"
    if any(v=="STALE_FEED" for v in states.values()):return "STALE_FEED"
    if any(v in ("MISSED_DEADLINE","NOT_PREGAME","TOO_CLOSE_TO_TIP") for v in states.values()) and not any(e["state"]=="pre" and not e["postponed"] for e in events.values()):return "BLOCKED_MISSED_WINDOW"
    return "BLOCKED_NO_INPUTS"
def exclusive(path,doc):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("xb") as f:f.write(canonical(doc)+b"\n")
def run(a):
    t=now();out=Path(a.out);out.mkdir(parents=True,exist_ok=True);ledger=Path(a.ledger)
    summary={"cohort":COHORT,"checked_at_utc":t.isoformat(),"production_changed":False,"status":"BLOCKED_NO_INPUTS","scheduled_games":None,"emitted_games":[],"existing_games":[],"game_states":{},"rank_parameters_sha256":sha(canonical(RANK_PARAMS))}
    try:
        events,schedule_sha,url=fetch_schedule(t);summary.update(scheduled_games=len(events),schedule_sha256=schedule_sha,schedule_source=url)
        if not events:
            summary.update(status="OFF_SLATE",coverage_complete=True)
            (out/"manifest.json").write_bytes(canonical(summary)+b"\n");print("NBA_LIVE_SHADOW_STATUS",json.dumps(summary,sort_keys=True));return 0
        latest,doc_sha=file_json(Path(a.source)/"docs/nba_v5_latest/latest.json")
        readiness,ready_sha=file_json(Path(a.source)/"docs/nba_v5_latest/readiness.json")
        official,injury_sha=file_json(Path(a.source)/"docs/nba_v5_latest/official_report.json")
        info,info_sha=file_json(Path(a.source)/"docs/nba_v5_latest/information_receipt.json")
        if latest["model_version"]!=readiness["model_version"] or latest["generated_at_utc"]!=readiness["document_generated_at_utc"]:raise ValueError("source readiness identity conflict")
        gmap={str(g["game_id"]):g for g in latest["games"]};rmap={str(r["game_id"]):r for r in readiness["games"]}
        if len(gmap)!=len(latest["games"]) or len(rmap)!=len(readiness["games"]):raise ValueError("duplicate source game")
        eligible=[]
        for gid,e in events.items():
            old=ledger/(gid+".json")
            if old.exists():
                row,_=file_json(old)
                if row["tipoff_utc"]!=e["tipoff_utc"]:summary["game_states"][gid]="SCHEDULE_REVISION_REQUIRED";continue
                if row.get("cohort")!=COHORT:raise ValueError("ledger identity conflict")
                conf=ledger.parent/"confirmations"/(gid+".json")
                if not conf.exists():summary["game_states"][gid]="PERSISTENCE_UNVERIFIED";continue
                proof,_=file_json(conf)
                if proof.get("receipt_sha256")!=sha(old.read_bytes()) or not proof.get("persisted_before_tip") or utc(proof["push_ack_at_utc"])>=utc(e["tipoff_utc"]):summary["game_states"][gid]="PERSISTENCE_UNVERIFIED";continue
                summary["existing_games"].append(gid);summary["game_states"][gid]="ALREADY_CAPTURED";continue
            g=gmap.get(gid);r=rmap.get(gid)
            state=classify(g,r,e,t);summary["game_states"][gid]=state
            if state=="ELIGIBLE":eligible.append(gid)
        if eligible:
            sys.path.insert(0,str(Path(a.model).resolve()))
            from nba.nba_four_market_shadow import build_game,historical
            from nba.nba_four_market_availability_research import collect
            archive=Path(a.model)/"docs/nba_v5_archive/first";grades=Path(a.model)/"docs/nba_v5_grades/first"
            av,train,_=collect(str(archive),str(grades));h,players,teams=historical(str(archive),str(grades))
            for gid in eligible:
                g=gmap[gid];stamp=utc(g["forecast_at_utc"]);tip=utc(events[gid]["tipoff_utc"])
                if classify(g,rmap[gid],events[gid],now())!="ELIGIBLE":
                    summary["game_states"][gid]="STALE_OR_LATE_AFTER_FIT";continue
                r,reason=build_game((stamp,tip,g,None,sha(canonical(g))),av,train,h,players,teams)
                if r is None:summary["game_states"][gid]="BLOCKED_"+str(reason).upper();continue
                capture=now()
                if classify(g,rmap[gid],events[gid],capture)!="ELIGIBLE":
                    summary["game_states"][gid]="STALE_OR_LATE_AFTER_FIT";continue
                # Exact source evidence is retained; do not infer unlisted players active.
                report_time=utc(official["published_at_utc"]);report_capture=utc(official["captured_at_utc"])
                report_ok=report_time<=report_capture<=stamp and stamp-report_time<=dt.timedelta(minutes=30)
                source_info=info.get(gid,{})
                r.update(cohort=COHORT,version=RANK_PARAMS["version"],rank_parameters=RANK_PARAMS,rank_parameters_sha256=summary["rank_parameters_sha256"],
                         generated_at_utc=capture.isoformat(),source_git_sha=a.source_sha,model_git_sha=TRAIN_REF,
                         source_document_sha256=doc_sha,source_readiness_sha256=ready_sha,independent_schedule_sha256=schedule_sha,
                         source_information_sha256=info_sha,official_report_snapshot_sha256=injury_sha,
                         official_report_published_at_utc=official["published_at_utc"],official_report_captured_at_utc=official["captured_at_utc"],
                         official_report_source_sha256=official.get("source_sha256"),official_report_fresh_at_source=report_ok,
                         official_matched_player_count=source_info.get("official_matched_player_count"),certified_active_roster=False,
                         not_production=True,not_bets=True,market_price_status="UNAVAILABLE_NO_AUTHORIZED_QUOTE",
                         decision_time_market_probability=None,closing_market_probability=None,vig=None,
                         closing_quote_contract="append independent immutable close receipt later; never mutate forecast")
                exclusive(out/"receipts"/(gid+".json"),r)
                summary["emitted_games"].append(gid);summary["game_states"][gid]="ACTIVE_EMITTED"
        summary["status"]=health(events,summary["emitted_games"],summary["existing_games"],summary["game_states"])
        summary["coverage_complete"]=all(v in ("ACTIVE_EMITTED","ALREADY_CAPTURED") or events[k]["postponed"] for k,v in summary["game_states"].items())
        summary["fresh_source_games"]=len(eligible)
        summary["source_generated_at_utc"]=latest["generated_at_utc"]
    except Exception as ex:
        summary["status"]="BLOCKED_SOURCE_OR_VALIDATION"
        summary["error"]=type(ex).__name__+": "+str(ex)[:400]
    (out/"manifest.json").write_bytes(canonical(summary)+b"\n")
    print("NBA_LIVE_SHADOW_STATUS",json.dumps(summary,sort_keys=True))
    return 0 if summary["status"] in ("ACTIVE_EMITTED","ACTIVE_ALREADY_CAPTURED","OFF_SLATE","SLATE_POSTPONED") else 2
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for k in ("source","model","ledger","out","source-sha"):p.add_argument("--"+k,required=True)
    raise SystemExit(run(p.parse_args()))
