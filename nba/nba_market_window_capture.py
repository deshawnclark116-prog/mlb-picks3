"""Separate early/late unpriced NBA source receipts. No odds calls.
Never mutate the first capture for an event/window. The caller must append
a durable Git push acknowledgment before judging a receipt prospective.
"""
import argparse,datetime as dt,json,sys
from pathlib import Path
from nba.nba_parallel_shadow_live import utc,now,canonical,sha,file_json,fetch_schedule,classify,exclusive,TRAIN_REF
from nba.nba_market_line_bridge import bind,strict_window,HASH
WINDOW_SCHEMA="NBA_MARKET_SHADOW_SOURCE_WINDOW_V1"
def key(gid,window):
    if not str(gid).isdigit() or window not in ("early","late"):raise ValueError("invalid receipt key")
    return f"{gid}-{window}"
def confirmed(path,proof,tip):
    if not path.exists() or not proof.exists():return False
    b=path.read_bytes();r=json.loads(b);p=json.loads(proof.read_bytes())
    return r.get("schema")==WINDOW_SCHEMA and r.get("tipoff_utc")==tip and p.get("receipt_sha256")==sha(b) and p.get("persisted_before_tip") is True and utc(p["push_ack_at_utc"])<utc(tip)
def run(a):
    t=now();out=Path(a.out);out.mkdir(parents=True,exist_ok=True);ledger=Path(a.ledger)
    s=dict(schema=WINDOW_SCHEMA,checked_at_utc=t.isoformat(),status="BLOCKED_NO_INPUTS",states={},emitted=[],existing=[],market_status="UNPRICED_SOURCE_ONLY",production_changed=False)
    try:
        events,sch,_=fetch_schedule(t);s.update(scheduled_games=len(events),schedule_sha256=sch)
        due={}
        for gid,e in events.items():
            if e["state"]!="pre" or e["postponed"]:continue
            window=strict_window(t,utc(e["tipoff_utc"]))
            if window:due[gid]=(e,window)
        if not due:s["status"]="OFF_SLATE" if not events else "NO_WINDOW_DUE"
        else:
            src=Path(a.source)/"docs/nba_v5_latest";raw=(src/"latest.json").read_bytes();doc=json.loads(raw)
            ready,readyhash=file_json(src/"readiness.json");official,oh=file_json(src/"official_report.json")
            if doc["model_version"]!=ready["model_version"] or doc["generated_at_utc"]!=ready["document_generated_at_utc"]:raise ValueError("readiness source mismatch")
            gs={str(g["game_id"]):g for g in doc["games"]};rs={str(r["game_id"]):r for r in ready["games"]}
            if len(gs)!=len(doc["games"]) or len(rs)!=len(ready["games"]):raise ValueError("duplicate source game")
            eligible=[]
            for gid,(e,w) in due.items():
                k=key(gid,w);receipt=ledger/"receipts"/(k+".json");proof=ledger/"confirmations"/(k+".json")
                if receipt.exists():
                    if confirmed(receipt,proof,e["tipoff_utc"]):s["existing"].append(k);s["states"][k]="ALREADY_CAPTURED"
                    else:s["states"][k]="BLOCKED_PERSISTENCE_OR_SCHEDULE"
                    continue
                state=classify(gs.get(gid),rs.get(gid),e,now());s["states"][k]=state
                if state=="ELIGIBLE":eligible.append((gid,e,w,k))
            if eligible:
                sys.path.insert(0,str(Path(a.model).resolve()))
                import nba
                nba.__path__=[str(Path(a.model).resolve()/"nba"),*list(nba.__path__)]
                from nba.nba_four_market_shadow import build_game,historical
                from nba.nba_four_market_availability_research import collect
                archive=Path(a.model)/"docs/nba_v5_archive/first";grades=Path(a.model)/"docs/nba_v5_grades/first"
                av,train,_=collect(str(archive),str(grades));h,players,teams=historical(str(archive),str(grades))
                for gid,e,w,k in eligible:
                    g=gs[gid];stamp=utc(g["forecast_at_utc"]);tip=utc(e["tipoff_utc"])
                    if strict_window(now(),tip)!=w or classify(g,rs[gid],e,now())!="ELIGIBLE":s["states"][k]="STALE_OR_WINDOW_CLOSED";continue
                    r,reason=build_game((stamp,tip,g,None,sha(canonical(g))),av,train,h,players,teams)
                    if r is None:s["states"][k]="BLOCKED_"+str(reason).upper();continue
                    decision=now()
                    if strict_window(decision,tip)!=w or classify(g,rs[gid],e,decision)!="ELIGIBLE":s["states"][k]="STALE_OR_WINDOW_CLOSED";continue
                    r.update(model_git_sha=TRAIN_REF,source_git_sha=a.source_sha,source_document_sha256=sha(raw),
                             generated_at_utc=decision.isoformat(),not_production=True)
                    _,rows=bind(raw,r,a.source_sha)
                    pub=utc(official["published_at_utc"]);captured=utc(official["captured_at_utc"])
                    report_fresh=pub<=captured<=stamp and stamp-pub<=dt.timedelta(minutes=30)
                    receipt=dict(schema=WINDOW_SCHEMA,window=w,game_id=gid,tipoff_utc=r["tipoff_utc"],decision_at_utc=decision.isoformat(),
                        parent=r,distributions=rows,rank6_mkt_policy_hash=HASH,source_readiness_sha256=readyhash,
                        schedule_sha256=sch,official_report_sha256=oh,official_report_fresh_at_forecast=report_fresh,
                        official_report_published_at_utc=official["published_at_utc"],certified_active_roster=False,
                        starter_evidence_counts={str(x):sum(z["starter_evidence"]==x for z in rows) for x in set(z["starter_evidence"] for z in rows)},
                        market_status="UNPRICED_SOURCE_ONLY",not_production=True,not_bets=True)
                    persist=now()
                    if strict_window(persist,tip)!=w or classify(g,rs[gid],e,persist)!="ELIGIBLE":s["states"][k]="STALE_OR_WINDOW_CLOSED";continue
                    if not rows:s["states"][k]="BLOCKED_ZERO_DISTRIBUTIONS";continue
                    exclusive(out/"receipts"/(k+".json"),receipt);s["emitted"].append(k);s["states"][k]="SOURCE_RECEIPT_EMITTED"
            if s["emitted"]:s["status"]="SOURCE_RECEIPT_EMITTED"
            elif len(s["existing"])==len(due):s["status"]="ACTIVE_ALREADY_CAPTURED"
            s["due_windows"]=len(due);s["coverage_complete"]=len(s["existing"])+len(s["emitted"])==len(due)
    except Exception as e:s["status"]="BLOCKED_SOURCE_OR_VALIDATION";s["error"]=type(e).__name__+": "+str(e)[:250]
    (out/"manifest.json").write_bytes(canonical(s)+b"\n");print("NBA_MARKET_WINDOW_STATUS",json.dumps(s,sort_keys=True))
    return 0 if s["status"] in ("SOURCE_RECEIPT_EMITTED","ACTIVE_ALREADY_CAPTURED","OFF_SLATE","NO_WINDOW_DUE") else 2
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for n in ("source","source-sha","model","ledger","out"):p.add_argument("--"+n,required=True)
    raise SystemExit(run(p.parse_args()))
