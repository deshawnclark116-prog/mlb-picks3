"""Research-only, immutable common availability input contract.

A verified OUT is shared evidence, NOT a shared estimator of P(plays).
Use the actual pre-simulation fixture/roster, not simulated forecast rows.
No HTTP, model fitting, sportsbook inputs, or silent fallback in this module.
"""
from __future__ import annotations
import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from nba.nba_v5_official_injuries import for_forecasts
from nba.nba_live_injury_source import validate as validate_espn
SCHEMA="NBA_SHARED_PRETIP_AVAILABILITY_V1"
GAP=dt.timedelta(minutes=15)
OFFICIAL_FRESH=dt.timedelta(hours=2)
def utc(s):
    t=s if isinstance(s,dt.datetime) else dt.datetime.fromisoformat(str(s).replace("Z","+00:00"))
    if t.tzinfo is None:raise ValueError("NBA_SHARED_NAIVE_TIMESTAMP")
    return t.astimezone(dt.timezone.utc)
def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
def key(g,t,p):return (str(g),str(t),str(p))
def build_snapshot(*,roster_doc,espn_snapshot,official_snapshot,confirmed,freeze_at):
    """All inputs must have been obtained before this call. Freeze before simulation."""
    now=utc(freeze_at)
    validate_espn(espn_snapshot,now)
    if (official_snapshot.get("schema")!="NBA_OFFICIAL_INJURY_REPORT_SNAPSHOT_V1"
        or official_snapshot.get("source_kind")!="NBA_OFFICIAL_PDF_PREGAME_STATUS"
        or not str(official_snapshot.get("report_url","")).startswith("https://ak-static.cms.nba.com/")
        or not isinstance(official_snapshot.get("reports"),list)
        or len(official_snapshot["reports"])<5):
        raise ValueError("NBA_SHARED_OFFICIAL_SOURCE_MISSING")
    pub=utc(official_snapshot["published_at_utc"]);cap=utc(official_snapshot["captured_at_utc"])
    if not pub<=cap<=now or now-pub>OFFICIAL_FRESH or not re.fullmatch(r"[a-f0-9]{64}",str(official_snapshot.get("source_sha256",""))):
        raise ValueError("NBA_SHARED_OFFICIAL_SOURCE_STALE_OR_UNTRUSTED")
    roster_index={};player_team={}
    for g in roster_doc["games"]:
        gid=str(g["game_id"])
        tip=utc(g["tipoff_utc"])
        if now>tip-GAP:raise ValueError("NBA_SHARED_AFTER_CUTOFF")
        tids={str(g["home_id"]),str(g["away_id"])}
        for r in g["rows"]:
            k=key(gid,r["team_id"],r["player_id"])
            if k in roster_index or k[1] not in tids or not k[2].isdigit() or not r.get("player"):raise ValueError("NBA_SHARED_ROSTER_IDENTITY")
            if (gid,k[2]) in player_team and player_team[gid,k[2]]!=k[1]:raise ValueError("NBA_SHARED_PLAYER_ON_BOTH_TEAMS")
            player_team[gid,k[2]]=k[1]
            roster_index[k]={"game_id":gid,"team_id":k[1],"player_id":k[2],"player":r["player"],"tipoff_utc":tip.isoformat()}
    official_matches=for_forecasts(official_snapshot,roster_doc,now)
    off={}
    for gid,rows in official_matches.items():
        for row in rows:
            k=key(gid,row["team_id"],row["player_id"])
            if k not in roster_index or k in off:raise ValueError("NBA_SHARED_OFFICIAL_IDENTITY")
            off[k]=row
    espn={(str(r["team_id"]),str(r["player_id"])):r for r in espn_snapshot["injuries"]}
    cert={}
    for gid,records in confirmed.items():
        for r in records:
            k=key(gid,r["team_id"],r["player_id"])
            if k not in roster_index or k in cert or r.get("status")!="ACTIVE" or r.get("independently_verified") is not True or utc(r["published_at_utc"])>now or not str(r.get("source_url","")).startswith("https://"):
                raise ValueError("NBA_SHARED_CONFIRMED_IDENTITY_OR_TIME")
            cert[k]=r
    rows=[]
    for k,r in sorted(roster_index.items()):
        er=espn.get(k[1:]);o=off.get(k);c=cert.get(k)
        evidence=[]
        if er:
            evidence.append({"source":"espn_injury_snapshot","status":er["source_reported_status"],"published_at":er.get("source_entry_date_utc") or espn_snapshot["captured_at_utc"],"source_url":espn_snapshot["source_url"],"detail":er.get("detail"),"game_specific":False})
        if o:
            evidence.append({"source":"official_nba_injury_report","status":o["status"],"published_at":o["published_at_utc"],"source_url":o["report_url"],"reason":o.get("reason"),"game_specific":True})
        if c:
            evidence.append({"source":"nba_confirmed_active","status":"ACTIVE","published_at":c["published_at_utc"],"source_url":c["source_url"],"game_specific":True})
        if c and o and o["status"]=="OUT":raise ValueError("NBA_SHARED_CONFIRMED_ACTIVE_OFFICIAL_OUT_CONFLICT")
        hard_out=bool((o and o["status"]=="OUT") or (not c and (not o or o["status"] not in ("AVAILABLE", "PROBABLE", "QUESTIONABLE", "DOUBTFUL")) and er and er["source_reported_status"]=="OUT"))
        state="OUT" if hard_out else "CONFIRMED_ACTIVE" if c else (o["status"] if o else er["source_reported_status"] if er else "UNKNOWN")
        rows.append({**r,"hard_out":hard_out,"resolved_status":state,"evidence":evidence})
    payload={"schema":SCHEMA,"frozen_at_utc":now.isoformat(),"official_source_sha256":official_snapshot["source_sha256"],"official_payload_sha256":digest(official_snapshot),"espn_source_sha256":espn_snapshot["source_sha256"],"espn_payload_sha256":digest(espn_snapshot),"roster_sha256":digest(roster_doc),"absence_from_report_is_not_active":True,"games":sorted({str(g["game_id"]) for g in roster_doc["games"]}),"rows":rows}
    return {"payload":payload,"sha256":digest(payload)}
def validate_envelope(envelope,*,consumer_asof,expected_hash=None):
    payload=envelope["payload"];h=digest(payload)
    if payload.get("schema")!=SCHEMA or h!=envelope.get("sha256") or (expected_hash is not None and h!=expected_hash):
        raise ValueError("NBA_SHARED_HASH_MISMATCH")
    if utc(payload["frozen_at_utc"])>utc(consumer_asof):raise ValueError("NBA_SHARED_SOURCE_AFTER_CONSUMER")
    for r in payload["rows"]:
        if utc(payload["frozen_at_utc"])>utc(r["tipoff_utc"])-GAP:raise ValueError("NBA_SHARED_AFTER_CUTOFF")
        if any(utc(e["published_at"])>utc(payload["frozen_at_utc"]) for e in r["evidence"]):raise ValueError("NBA_SHARED_FUTURE_EVIDENCE")
    return payload
def write_once(path,envelope):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    with p.open("x") as f:json.dump(envelope,f,sort_keys=True,indent=2,allow_nan=False);f.write("\n")
def v3_statuses(envelope,gid,tid,consumer_asof):
    p=validate_envelope(envelope,consumer_asof=consumer_asof)
    out=[]
    for r in p["rows"]:
        if r["game_id"]!=str(gid) or r["team_id"]!=str(tid):continue
        state="OUT" if r["hard_out"] else "ACTIVE" if r["resolved_status"]=="CONFIRMED_ACTIVE" else None
        if state:
            e=next(e for e in reversed(r["evidence"]) if e["status"]==state)
            out.append({"team_id":str(tid),"player_id":r["player_id"],"status":state,"independently_verified":True,"source_url":e["source_url"],"published_at_utc":e["published_at"]})
    return out
def validate_parent(envelope,parent,consumer_asof):
    p=validate_envelope(envelope,consumer_asof=consumer_asof,expected_hash=parent.get("shared_availability_sha256"))
    if parent.get("shared_availability_sha256")!=envelope["sha256"]:raise ValueError("NBA_SHARED_PARENT_HASH_MISSING")
    if any(str(g["game_id"]) not in p["games"] for g in parent["games"]):raise ValueError("NBA_SHARED_PARENT_GAME_SCOPE")
    identities={key(r["game_id"],r["team_id"],r["player_id"]) for r in p["rows"]}
    hard={key(r["game_id"],r["team_id"],r["player_id"]) for r in p["rows"] if r["hard_out"]}
    for g in parent["games"]:
        for r in g["rows"]:
            k=key(g["game_id"],r["team_id"],r["player_id"])
            if k not in identities:raise ValueError("NBA_SHARED_FORECAST_IDENTITY_NOT_IN_SOURCE_ROSTER")
            if k in hard and (r["reported_status"]!="OUT" or r["p_active"]!=0):raise ValueError("NBA_SHARED_HARD_OUT_VIOLATION")
    return p
def v5_receipts(envelope,parent,consumer_asof):
    payload=validate_parent(envelope,parent,consumer_asof)
    result={g:{"retrieved_at":payload["frozen_at_utc"],"reports":[]} for g in payload["games"]}
    for r in payload["rows"]:
        for e in r["evidence"]:
            # Official evidence takes precedence; V5 retains its own learned
            # participation probabilities for unresolved players.
            if e["source"]=="nba_confirmed_active":continue
            result[r["game_id"]]["reports"].append({"team_id":r["team_id"],"player_id":r["player_id"],"player":r["player"],"source":e["source"],"status":e["status"],"published_at":e["published_at"],"reason":e.get("reason"),"detail":e.get("detail"),"report_url":e["source_url"]})
    return result

def game_states(payload,gid):
    rows=[r for r in payload["rows"] if r["game_id"]==str(gid)]
    return ({r["player_id"] for r in rows if r["hard_out"]},
            {r["player_id"] for r in rows if r["resolved_status"]=="CONFIRMED_ACTIVE"})
