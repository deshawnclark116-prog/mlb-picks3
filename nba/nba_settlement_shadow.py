"""Read-only reconciliation of original NBA V2 and V5 grading coverage.

A shared, row-isolated final-outcome reader. No predictor imports, no
production grade writes, no outcome-inferred forecasts. ESPN-only evidence
is provisional even when an existing ESPN-derived V5 grade agrees.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import datetime as dt
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import time
import random
import urllib.error
import urllib.parse
import urllib.request

UTC=dt.timezone.utc
MARKETS={"points":"PTS","rebounds":"REB","assists":"AST","three_pointers_made":"3PT"}
ESPN="https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event="
REPO="deshawnclark116-prog/mlb-picks3"
BASE="666f208624856c742fa51184c80e01216d37c955"

def sha(b):return hashlib.sha256(b).hexdigest()
def canonical(o):return json.dumps(o,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def stamp(v):
    t=dt.datetime.fromisoformat(str(v).replace("Z","+00:00"))
    if t.tzinfo is None:raise ValueError("missing timezone")
    return t.astimezone(UTC)
def write(p,obj):
    with p.open("x") as h:json.dump(obj,h,indent=2,sort_keys=True,allow_nan=False)
def integer(v):
    s=str(v).strip()
    if not s.isdecimal():raise ValueError("missing/noninteger stat")
    return int(s)
def minutes(v):
    s=str(v).strip()
    if ":" in s:
        a,b=s.split(":")
        a,b=integer(a),integer(b)
        if b>=60:raise ValueError("invalid seconds")
        n=a+b/60
    else:n=float(s)
    if not math.isfinite(n) or not 0<=n<=65:raise ValueError("invalid minutes")
    return round(n,4)
def made(v):
    a,b=str(v).strip().split("-")
    a,b=integer(a),integer(b)
    if a>b:raise ValueError("made exceeds attempts")
    return a

def parse_final(raw,g):
    """Identity is resolved from original IDs, never display strings."""
    h=raw["header"];c=h["competitions"][0];gid=str(g["game_id"])
    if str(h["id"])!=gid or str(c["id"])!=gid:raise ValueError("EVENT_ID_MISMATCH")
    teams={x["homeAway"]:x for x in c["competitors"]}
    if set(teams)!={"home","away"} or any(str(teams[s]["team"]["id"])!=str(g[s+"_id"]) for s in teams):
        raise ValueError("TEAM_ID_MISMATCH")
    if stamp(c["date"])!=stamp(g["tipoff_utc"]):raise ValueError("SCHEDULE_START_REVISION")
    st=c["status"]["type"]
    if st.get("name")!="STATUS_FINAL" or st.get("completed") is not True:
        return {"status":"AWAITING_OFFICIAL" if st.get("state")=="in" else "PENDING_START","provider_status":st.get("name")}
    scores={str(v["team"]["id"]):integer(v["score"]) for v in teams.values()}
    blocks=raw["boxscore"]["players"]
    if len(blocks)!=2 or {str(x["team"]["id"]) for x in blocks}!=set(scores):
        raise ValueError("INCOMPLETE_TEAM_BOX")
    actual={};placeholder_fields=collections.Counter();errors=[]
    sums=collections.Counter()
    for club in blocks:
        tid=str(club["team"]["id"])
        groups=[v for v in club["statistics"] if {"MIN",*MARKETS.values()}.issubset(set(v.get("labels") or []))]
        if len(groups)!=1:raise ValueError("AMBIGUOUS_STAT_SCHEMA")
        grp=groups[0];labels=grp["labels"]
        if len(labels)!=len(set(labels)):raise ValueError("DUPLICATE_FIELDS")
        for p in grp["athletes"]:
            pid=str((p.get("athlete") or {}).get("id") or "")
            vals=p.get("stats")
            if not pid:
                if vals:raise ValueError("UNIDENTIFIED_PLAYER_WITH_STATS")
                continue
            key=(tid,pid)
            if key in actual:raise ValueError("DUPLICATE_PLAYER")
            s=dict(zip(labels,vals)) if isinstance(vals,list) and len(vals)==len(labels) else {}
            for label,val in s.items():
                if str(val).strip() in ("--","-",""):placeholder_fields[label]+=1
            # Only an explicit source DNP is treated as DNP. An empty row
            # or absent player never becomes a fabricated zero or loss.
            if p.get("didNotPlay") is True:
                if s and any(str(s[k]).strip() not in ("0","0.0","0:00","00:00","0-0","--","-","") for k in ("MIN",*MARKETS.values())):
                    raise ValueError("DNP_CONTRADICTS_STATS")
                actual[key]={"status":"EXPLICIT_DNP","stats":{}}
                continue
            try:
                mn=minutes(s["MIN"])
                # A rounded 0:00 with explicit played flag may be legitimate.
                if mn<=0 and p.get("didNotPlay") is not False:raise ValueError("participation unverified")
            except (KeyError,ValueError,TypeError):
                actual[key]={"status":"PARTICIPATION_UNVERIFIED","stats":{}}
                continue
            stats={}
            for market,label in MARKETS.items():
                try:stats[market]=made(s[label]) if label=="3PT" else integer(s[label])
                except (KeyError,ValueError,TypeError):errors.append({"team_id":tid,"player_id":pid,"market":market})
            if "points" in stats and "three_pointers_made" in stats and stats["points"]<3*stats["three_pointers_made"]:
                raise ValueError("SCORING_CONTRADICTION")
            if "points" in stats:sums[tid]+=stats["points"]
            actual[key]={"status":"PLAYED","minutes":mn,"stats":stats}
    if any(sums[t]!=score for t,score in scores.items()):
        raise ValueError("PLAYER_POINT_TOTAL_DOES_NOT_MATCH_FINAL")
    return {"status":"FINAL","scores":scores,"actual":actual,"missing_fields":dict(placeholder_fields),"row_errors":errors}

def fetch_bytes(url, attempts=3):
    """Retry only transient HTTP/transport failures; never retry a bad schema."""
    req=urllib.request.Request(url,headers={"User-Agent":"PropEdgeNBAShadow/1.0","Accept":"application/json"})
    for trial in range(attempts):
        try:
            with urllib.request.urlopen(req,timeout=25) as r:
                return r.read(),trial+1
        except urllib.error.HTTPError as exc:
            if exc.code not in (429,500,502,503,504) or trial==attempts-1:raise
        except (OSError,TimeoutError):
            if trial==attempts-1:raise
        time.sleep(0.5*(2**trial)+random.uniform(0,0.25))
    raise RuntimeError("unreachable")

def proof(path):
    token=os.environ.get("GITHUB_TOKEN")
    if not token:return None
    q=urllib.parse.urlencode({"sha":BASE,"path":path,"per_page":1})
    req=urllib.request.Request(f"https://api.github.com/repos/{REPO}/commits?{q}",
        headers={"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json","User-Agent":"PropEdgeSettlementAudit"})
    with urllib.request.urlopen(req,timeout=20) as r:rows=json.load(r)
    if not rows:return None
    c=rows[0];return {"commit":c["sha"],"commit_time_utc":c["commit"]["committer"]["date"]}

def state_actual(outcome,team,pid,market):
    a=outcome["actual"].get((str(team),str(pid)))
    if a is None:return "PARTICIPATION_UNVERIFIED",None
    if a["status"]!="PLAYED":return a["status"],None
    if market not in a["stats"]:return "PLAYER_STAT_FIELD_ABSENT",None
    return "SINGLE_SOURCE_PROVISIONAL",a["stats"][market]

def scan(repo):
    games={};manifest={}
    for p in sorted((repo/"docs/nba_rolling_predictions").glob("*.json")):
        raw=p.read_bytes();d=json.loads(raw);saved=stamp(d["generated_at_utc"]);rel=str(p.relative_to(repo))
        if d.get("games_forecast")!=len(d["forecasts"]) or d.get("number_of_player_stat_predictions")!=sum(len(g["players"])*4 for g in d["forecasts"]):raise ValueError("ARCHIVE_COUNT_MISMATCH")
        manifest[rel]={"sha256":sha(raw),"saved_at_utc":d["generated_at_utc"]}
        for g in d["forecasts"]:
            gid=str(g["game_id"])
            if gid in games or saved>=stamp(g["tipoff_utc"]):raise ValueError("DUPLICATE_OR_POSTTIP_ORIGINAL")
            ids=set()
            for r in g["players"]:
                if (r["forecast_id"] in ids or str(r["game_id"])!=gid or stamp(r["forecast_generated_at_utc"])!=saved
                    or str(r["team_id"]) not in (str(g["home_id"]),str(g["away_id"])) or set(r["predictions"])!=set(MARKETS)
                    or stamp(r["tipoff_utc"])!=stamp(g["tipoff_utc"])):raise ValueError("FORECAST_IDENTITY_MISMATCH")
                ids.add(r["forecast_id"])
            games[gid]=(g,rel,d["generated_at_utc"])
    return games,manifest

def listed(repo,folder,suffix):
    paths=subprocess.check_output(["git","-C",str(repo),"ls-tree","-r","--name-only","HEAD",folder],text=True).splitlines()
    return {Path(p).name.removesuffix(suffix) for p in paths if p.endswith(suffix)}

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--repo",type=Path,required=True);ap.add_argument("--out",type=Path,required=True);a=ap.parse_args()
    repo=a.repo;out=a.out;out.mkdir(parents=True,exist_ok=False);rawdir=out/"raw";rawdir.mkdir()
    originals,manifest=scan(repo)
    priorpath=repo/"docs/nba_v2_rolling_player_grades.json";prior=json.loads(priorpath.read_bytes())
    before={r["forecast_id"]:r for r in prior["player_rows"]}
    if len(before)!=len(prior["player_rows"]):raise ValueError("DUPLICATE_PRIOR_GRADE_KEYS")
    v5=listed(repo,"docs/nba_v5_archive/first",".json.gz");v5graded=listed(repo,"docs/nba_v5_grades/first",".json")
    inventory=[];pending={}
    for gid,(g,rel,saved) in originals.items():
        for p in g["players"]:
            old=before.get(p["forecast_id"])
            if old:
                if (str(old["game_id"])!=gid or str(old["player_id"])!=str(p["player_id"]) or str(old["team_id"])!=str(p["team_id"])
                    or stamp(old["saved_original_utc"])!=stamp(saved)
                    or any(float(old["stats"][m]["original_prediction_if_played"])!=float(p["predictions"][m]) for m in MARKETS)):
                    raise ValueError("PRIOR_GRADE_ORIGINAL_MISMATCH")
            for m in MARKETS:
                row={"game_id":gid,"forecast_id":p["forecast_id"],"player_id":str(p["player_id"]),"team_id":str(p["team_id"]), "market":m,"original_projection":p["predictions"][m],"source_file":rel,"source_file_sha256":manifest[rel]["sha256"],"original_saved_utc":saved,"original_tip_utc":g["tipoff_utc"]}
                if old and old["stats"][m]["status"]!="WAITING_FOR_VERIFIED_FINAL_BOX":
                    row["status"]="EXISTING_GRADE_PRESERVED"
                else:
                    row["status"]="UNSETTLED";pending.setdefault(gid,[]).append(row)
                inventory.append(row)
    if len(inventory)!=4*sum(len(g["players"]) for g,_,_ in originals.values()):raise AssertionError("ROW_LOSS")
    if set(before)-{r["forecast_id"] for r in inventory}:raise ValueError("PRIOR_WITHOUT_ORIGINAL")
    def fetch(gid):
        try:
            b,attempts=fetch_bytes(ESPN+gid)
            with (rawdir/(gid+".json")).open("xb") as f:f.write(b)
            parsed=parse_final(json.loads(b),originals[gid][0])
            parsed["fetch_attempts"]=attempts
            return gid,(parsed,sha(b),dt.datetime.now(UTC).isoformat()),None
        except (ValueError,KeyError,TypeError,OSError) as e:return gid,None,str(e)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:results=dict((gid,(v,err)) for gid,v,err in pool.map(fetch,sorted(pending)))
    proofs={};per_game={};conflicts=[];comparison=collections.Counter()
    for gid,rows in sorted(pending.items()):
        fetched,err=results[gid];g,rel,saved=originals[gid]
        if not fetched:
            for r in rows:r.update(status="SOURCE_OR_IDENTITY_ERROR",reason=err)
            per_game[gid]={"error":err};continue
        outcome,h,at=fetched;per_game[gid]={k:v for k,v in outcome.items() if k not in ("actual",)}
        per_game[gid].update(source_sha256=h,retrieved_at_utc=at)
        if outcome["status"]!="FINAL":
            for r in rows:r.update(status=outcome["status"],outcome_sha256=h)
            continue
        if rel not in proofs:
            try:proofs[rel]=proof(rel)
            except Exception as e:proofs[rel]=None;per_game[gid]["proof_error"]=str(e)
        p=proofs[rel];valid=bool(p and stamp(saved)<=stamp(p["commit_time_utc"])<stamp(g["tipoff_utc"]))
        v5p=repo/f"docs/nba_v5_grades/first/{gid}.json"
        v5rows={}
        if v5p.exists():
            vg=json.loads(v5p.read_bytes())
            if str(vg["game_id"])!=gid or vg.get("kind")!="first":raise ValueError("WRONG_V5_GRADE_REFERENCE")
            for r in vg["rows"]:
                k=(str(r["player_id"]),r["market"])
                if k in v5rows:raise ValueError("DUPLICATE_V5_GRADE_KEY")
                v5rows[k]=r
        for r in rows:
            status,actual=state_actual(outcome,r["team_id"],r["player_id"],r["market"])
            if not valid:status="UNVERIFIED_PREGAME_TIMESTAMP"
            r.update(status=status,actual_candidate=actual,outcome_sha256=h,retrieved_at_utc=at,pregame_proof=p)
            v=v5rows.get((r["player_id"],r["market"]))
            if v is None:comparison["NO_V5_ROW"]+=1
            elif status=="SINGLE_SOURCE_PROVISIONAL":
                if v.get("played") is True and v.get("actual")==actual:comparison["SAME_SOURCE_AGREEMENT"]+=1
                else:
                    comparison["HISTORICAL_V5_DISAGREEMENT"]+=1;conflicts.append({"game_id":gid,"player_id":r["player_id"],"market":r["market"],"current_actual":actual,"prior_v5_actual":v.get("actual"),"prior_v5_played":v.get("played")})
                    r["status"]="HISTORICAL_GRADE_DISAGREEMENT"
            elif status=="EXPLICIT_DNP":
                comparison["SAME_SOURCE_DNP_AGREEMENT" if v.get("played") is False else "HISTORICAL_V5_DISAGREEMENT"]+=1
                if v.get("played") is not False:r["status"]="HISTORICAL_GRADE_DISAGREEMENT"
            else:comparison["NOT_COMPARABLE"]+=1
    counts=collections.Counter(r["status"] for r in inventory)
    report={"dry_run":True,"production_writes":False,"original_v2_games":len(originals),"original_v2_stat_rows":len(inventory),
       "prior_v2_sha256":sha(priorpath.read_bytes()),"v5_first_archive_games":len(v5),"v5_first_existing_grade_games":len(v5graded),
       "v5_first_archive_gaps":sorted(v5-v5graded),"v2_v5_shared_event_ids":len(set(originals)&v5),"v2_events_with_unsettled_rows":len(pending),
       "v2_events_with_final_evidence":sum(r.get("status")=="FINAL" for r in per_game.values()),"status_counts":dict(counts),
       "v5_same_source_comparison":dict(comparison),"historical_v5_conflicts":conflicts,"per_game":per_game,
       "existing_rows_changed":0,"note":"Read-only V2 ledger left-join. V5 prior grades are derived from ESPN, not independent quorum. Absence is not DNP. Candidate actuals never override historical records."}
    for n,v in [("manifest.json",manifest),("candidate_events.json",inventory),("report.json",report)]:write(out/n,v)
    print(json.dumps(report,indent=2))
    assert sum(counts.values())==len(inventory)
if __name__=="__main__":main()
