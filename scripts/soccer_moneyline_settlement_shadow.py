"""Settle archived soccer moneyline V2 forecasts without training or forecasting.

Read-only shadow for immutable first-seen receipts. Exact original league,
season, date, ordered teams and receipt ID. Source evidence is provisional;
Open-Matchday derived records are never counted as two independent sources.
"""
import argparse
import collections
import concurrent.futures
import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

UTC=dt.timezone.utc
REPO="deshawnclark116-prog/mlb-picks3"
BASE="666f208624856c742fa51184c80e01216d37c955"
SOURCE_ROOT="https://raw.githubusercontent.com/oladeeayo/open-matchday/master/data/"
LEAGUE=re.compile(r"^[A-Z]{2,4}_[1-9]_[a-z0-9-]+$")
HASH=re.compile(r"^[a-f0-9]{64}$")
def sha(b):return hashlib.sha256(b).hexdigest()
def canon(o):return json.dumps(o,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
def stamp(x):
    t=dt.datetime.fromisoformat(str(x).replace("Z","+00:00"))
    if t.tzinfo is None:raise ValueError("missing timezone")
    return t.astimezone(UTC)
def date(x):return dt.date.fromisoformat(x)
def key(f):return (f["league"],f["date"],f["home"],f["away"])
def validate(rec,path,commit_time):
    f=rec["forecast"]
    original_id=sha(canon([f["league"],f["season"],f["date"],f["home"],f["away"]]))[:32]
    if rec["id"]!=original_id or path!=original_id:raise ValueError("FROZEN_EVENT_ID_MISMATCH")
    if rec["model_version"]!="SOCCER_ML_ENSEMBLE_V2" or f["moneylineModelVersion"]!=rec["model_version"] or f["moneylineCapturedAt"]!=rec["captured_at_utc"]:
        raise ValueError("RECEIPT_MODEL_OR_TIMESTAMP_MISMATCH")
    if not LEAGUE.fullmatch(f["league"]) or f["league"].startswith("UEFA_") or f["season"]!="2026-27" or f["home"]==f["away"] or not f["home"] or not f["away"] or f["source"]!="open-matchday/fixture/"+f["league"]:
        raise ValueError("REGULATION_OR_SOURCE_IDENTITY_UNVERIFIED")
    if not all(HASH.fullmatch(rec[k]) for k in ("source_results_sha256","source_fixtures_sha256")):raise ValueError("MISSING_PREGAME_SOURCE_HASH")
    cap=stamp(rec["captured_at_utc"])
    boundary=dt.datetime.combine(date(f["date"]),dt.time(),UTC)
    if not commit_time or not cap<=stamp(commit_time)<boundary:raise ValueError("UNVERIFIED_PREGAME_DATE_BOUNDARY")
    if f.get("sourceListedKickoffUtc") and not cap<=stamp(commit_time)<stamp(f["sourceListedKickoffUtc"]):
        raise ValueError("UNVERIFIED_PREGAME_KICKOFF")
    for p in (f["probabilities"],f["originalMoneyline"]):
        v=[float(p[z]) for z in ("home","draw","away")]
        if not all(math.isfinite(x) and 0<=x<=1 for x in v) or abs(sum(v)-1)>.00031:
            raise ValueError("INVALID_ORIGINAL_PROBABILITY")
    return f

def parse_results(league,raw):
    if len(raw)>1500000:raise ValueError("PROVIDER_PAYLOAD_CAP")
    reader=csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    required={"date","home","away","ft_home","ft_away","source"}
    if not reader.fieldnames or len(set(reader.fieldnames))!=len(reader.fieldnames) or not required.issubset(reader.fieldnames):
        raise ValueError("PROVIDER_SCHEMA_ERROR")
    result={};issues={}
    for row in reader:
        k=(league,row.get("date"),row.get("home"),row.get("away"))
        if k in result or k in issues:
            issues[k]="DUPLICATE_SOURCE_EVENT";result.pop(k,None);continue
        try:
            date(row["date"])
            if not row["home"] or not row["away"] or row["home"]==row["away"] or not row["source"]:raise ValueError()
            if not all(re.fullmatch(r"[0-9]{1,2}",row[x] or "") for x in ("ft_home","ft_away")):raise ValueError()
            h,a=int(row["ft_home"]),int(row["ft_away"])
            if max(h,a)>35:raise ValueError()
            result[k]={"home_goals":h,"away_goals":a,"source":row["source"]}
        except (ValueError,TypeError,KeyError):issues[k]="PROVIDER_ROW_INVALID"
    return result,issues

def grade(p,h,a):
    y=0 if h>a else 2 if a>h else 1
    v=[float(p[z]) for z in ("home","draw","away")]
    side=0 if v[0]>=v[2] else 2
    return {"hit":side==y,"p":v[side],"brier":sum((x-(i==y))**2 for i,x in enumerate(v)),"logloss":-math.log(max(v[y],1e-10))}

def proof(path):
    token=os.environ.get("GITHUB_TOKEN")
    if not token:return None
    q=urllib.parse.urlencode({"sha":BASE,"path":path,"per_page":1})
    with urllib.request.urlopen(urllib.request.Request(f"https://api.github.com/repos/{REPO}/commits?{q}",
      headers={"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json","User-Agent":"PropEdgeSoccerSettlement"}),timeout=20) as r:
        a=json.load(r)
    return {"commit":a[0]["sha"],"commit_time_utc":a[0]["commit"]["committer"]["date"]} if a else None

def main():
    p=argparse.ArgumentParser();p.add_argument("--repo",type=Path,required=True);p.add_argument("--out",type=Path,required=True);a=p.parse_args()
    out=a.out;out.mkdir(parents=True,exist_ok=False);rawdir=out/"raw";rawdir.mkdir()
    root=a.repo/"docs/soccer_moneyline_v2";originals=sorted((root/"originals").glob("*.json"))
    rows={};manifest={};today=dt.datetime.now(UTC).date()
    def receipt(path):
        rel=str(path.relative_to(a.repo));b=path.read_bytes()
        r={"receipt_id":path.stem,"receipt_sha256":sha(b),"source_file":rel}
        try:
            rec=json.loads(b);pr=proof(rel);r["pregame_proof"]=pr
            f=validate(rec,path.stem,pr["commit_time_utc"] if pr else None)
            r.update(original=rec,league=f["league"],date=f["date"],kickoff_proof="SOURCE_LISTED_KICKOFF" if f.get("sourceListedKickoffUtc") else "PRIOR_UTC_DATE_BOUNDARY_ONLY")
            prior=root/"grades"/path.name
            if prior.exists():
                r.update(status="EXISTING_GRADE_PRESERVED",existing_grade_sha256=sha(prior.read_bytes()))
            elif date(f["date"])>=today:r["status"]="PENDING_OR_AWAITING_OFFICIAL"
            else:r["status"]="NEEDS_SOURCE"
        except Exception as e:r.update(status="IDENTITY_OR_PREGAME_PROOF_ERROR",reason=str(e))
        return r
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for r in pool.map(receipt,originals):rows[r["receipt_id"]]=r
    leagues=sorted({r["league"] for r in rows.values() if r["status"]=="NEEDS_SOURCE"})
    def fetch(league):
        try:
            url=SOURCE_ROOT+league+"/results_2627.csv"
            with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"PropEdgeSoccerSettlement"}),timeout=30) as resp:b=resp.read(1500001)
            with (rawdir/(league+".csv")).open("xb") as fp:fp.write(b)
            results,issues=parse_results(league,b)
            return league,(results,issues,sha(b),dt.datetime.now(UTC).isoformat()),None
        except Exception as e:return league,None,str(e)
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:outcomes={l:(v,e) for l,v,e in pool.map(fetch,leagues)}
    for r in rows.values():
        if r["status"]!="NEEDS_SOURCE":continue
        data,err=outcomes[r["league"]]
        if data is None:r.update(status="PROVIDER_SOURCE_ERROR",reason=err);continue
        lookup,issues,h,at=data;f=r["original"]["forecast"];k=key(f)
        r.update(outcome_source_sha256=h,outcome_retrieval_utc=at)
        if k in issues:r.update(status="PROVIDER_ROW_ERROR",reason=issues[k]);continue
        result=lookup.get(k)
        if result is None:r["status"]="AWAITING_OFFICIAL";continue
        # One source only, and date-only legacy receipts lack actual start-time proof.
        hgo,ago=result["home_goals"],result["away_goals"]
        r.update(status="SINGLE_SOURCE_PROVISIONAL",outcome=result,
           candidate_grades={"model":grade(f["probabilities"],hgo,ago),"incumbent":grade(f["originalMoneyline"],hgo,ago)})
    counts=collections.Counter(r["status"] for r in rows.values())
    report={"dry_run":True,"production_writes":False,"training_called":False,"training_integrity_gate_changed":False,
       "original_receipts":len(originals),"status_counts":dict(counts),"existing_rows_changed":0,"source_leagues_fetched":len(leagues),
       "source_errors":{l:e for l,(v,e) in outcomes.items() if e},"date_only_provisional_receipts":sum(r["status"]=="SINGLE_SOURCE_PROVISIONAL" and r["kickoff_proof"]=="PRIOR_UTC_DATE_BOUNDARY_ONLY" for r in rows.values()),
       "note":"Open-Matchday exact ordered legacy event key, one provider. No official grade publication, no model training or new forecast. Date-only originals still lack exact actual kickoff proof."}
    assert len(rows)==len(originals)==sum(counts.values())
    for n,v in [("report.json",report),("candidate_events.json",list(rows.values()))]:
        with (out/n).open("x") as fp:json.dump(v,fp,indent=2,allow_nan=False)
    print(json.dumps(report,indent=2))
if __name__=="__main__":main()
