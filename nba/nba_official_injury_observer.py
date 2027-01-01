"""Read-only 15-minute status-report observations, isolated from published forecasts."""
import argparse,datetime as dt,json
from pathlib import Path
from nba.nba_parallel_shadow_live import utc,now,sha,canonical,fetch_schedule,exclusive
from nba.nba_v5_official_injuries import fetch_snapshot
def classify(snapshot,started,completed):
    p=utc(snapshot["published_at_utc"])
    if not p<=started<=completed or snapshot["rows"]<=0 or snapshot["rows"]!=len(snapshot["reports"]):raise ValueError("invalid report chronology/count")
    if snapshot.get("game_active_roster_certified") is not False or snapshot.get("absence_from_report_does_not_mean_healthy") is not True:raise ValueError("invalid report semantics")
    return "FRESH_REPORT" if completed-p<=dt.timedelta(minutes=30) else "STALE_REPORT"
def run(a):
    t=now();out=Path(a.out);out.mkdir(parents=True,exist_ok=True);ledger=Path(a.ledger)
    m={"checked_at_utc":t.isoformat(),"status":"BLOCKED_NO_INPUTS","not_a_model_forecast":True,"certified_active_roster":False}
    try:
        events,h,url=fetch_schedule(t)
        active={k:v for k,v in events.items() if not v["postponed"] and v["state"]=="pre" and utc(v["tipoff_utc"])>t}
        m.update(scheduled_games=len(events),pregame_games=len(active),schedule_sha256=h,schedule_source=url)
        if not active:m["status"]="NO_PREGAME_WINDOW"
        else:
            start=now();report=fetch_snapshot(start);end=now();state=classify(report,start,end)
            # Capture completion, not merely request start. A published PDF
            # is never assumed to certify any player as dressed/active.
            publication=utc(report["published_at_utc"]).strftime("%Y%m%dT%H%M%SZ")
            key=publication+"-"+report["source_sha256"]+".json"
            valid=[gid for gid,e in active.items() if end<utc(e["tipoff_utc"])]
            imminent=[gid for gid in valid if utc(active[gid]["tipoff_utc"])-end<=dt.timedelta(hours=2)]
            m.update(status=state,published_at_utc=report["published_at_utc"],request_started_utc=start.isoformat(),
                retrieval_completed_utc=end.isoformat(),source_sha256=report["source_sha256"],report_url=report["report_url"],
                pregame_games_at_completion=valid,imminent_games=imminent,rows=report["rows"],snapshot_key=key)
            if not (ledger/key).exists():
                record={"schema":"NBA_OFFICIAL_INJURY_OBSERVATION_V1","request_started_utc":start.isoformat(),"retrieval_completed_utc":end.isoformat(),
                    "freshness_status_at_observation":state,"source_report":report,"independent_schedule_sha256":h,"pregame_games_at_completion":valid,
                    "certified_active_roster":False,"not_a_model_input_snapshot":True}
                exclusive(out/"reports"/key,record);m["new_observation"]=True
            else:
                prior=json.loads((ledger/key).read_text())
                if prior["source_report"]["source_sha256"]!=report["source_sha256"] or prior["source_report"]["published_at_utc"]!=report["published_at_utc"]:raise ValueError("existing report conflict")
                m["new_observation"]=False
    except Exception as ex:m.update(status="BLOCKED_NO_INPUTS",error=type(ex).__name__+": "+str(ex)[:400])
    (out/"manifest.json").write_bytes(canonical(m)+b"\n");print("NBA_INJURY_OBSERVER",json.dumps(m,sort_keys=True))
    return 2 if m["status"]=="BLOCKED_NO_INPUTS" or (m["status"]=="STALE_REPORT" and m.get("imminent_games")) else 0
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--out",required=True);p.add_argument("--ledger",required=True)
    raise SystemExit(run(p.parse_args()))
