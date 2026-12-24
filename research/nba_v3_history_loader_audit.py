"""Retrospective loader/source audit, never forecast or rewrite a past receipt."""
from __future__ import annotations
import datetime as dt,gzip,json,os,sys
from collections import Counter,defaultdict
from pathlib import Path
from nba.nba_v1_team_model import extract_events,datetime_utc,UTC
from nba.nba_v1_player_model import parse_final_boxscore,fetch_summary
from nba.nba_v2_rolling_predictions import select_recent_games
from nba.nba_v3_phase1_engine import source_hash,role_pool
from nba.nba_v2_firstseen_player_opening import compile_histories
from nba.nba_v3_history_source import ET,prior_eastern_day,history_summary,collect_v3_history
asof=datetime_utc("2026-12-24T00:49:05.683Z")
cache=Path(".cache/nba-v3-phase1")
out=Path("observer_output");out.mkdir(exist_ok=True)
v3=json.loads(Path("docs/nba_v3_latest/latest.json").read_text())
v5=json.loads(Path("docs/nba_v5_latest/latest.json").read_text())
assert v3["generated_at_utc"].startswith("2026-12-24T00:49:05"),v3["generated_at_utc"]
prior_bound=prior_eastern_day(asof)
cut=lambda date:datetime_utc(date).astimezone(ET).date()<=prior_bound
def load(path):
    op=gzip.open if str(path).endswith(".gz") else open
    with op(path,"rt") as f:return [json.loads(l) for l in f if l.strip()]
current_v5=load("nba/data/nba_v4_games_2026_27.jsonl")
prior_v5=load("nba/data/nba_v4_games_2025_26.jsonl.gz")
current_pre=[g for g in current_v5 if cut(g["date"])]
def v5_summary(gs):
    dates=[datetime_utc(g["date"]).date().isoformat() for g in gs]
    return {"min_game_date_utc":min(dates,default=None),"max_game_date_utc":max(dates,default=None),"distinct_game_dates":len(set(dates)),"games":len(gs),"played_box_rows":sum(len(g["players"]) for g in gs)}
players={};targets={"Darius Acuff Jr.","Domantas Sabonis","De'Andre Hunter","Zach LaVine","Caleb Martin","Baba Miller"}
for g in v3["games"]:
    for team,rows in g["source_roster"].items():
        for r in rows:
            if r["player"] in targets:players[str(r["player_id"])]={"name":r["player"],"team_id":str(team),"original_v3_prior_boxes":r["prior_box_games"]}
assert len(players)==6,players
for pid,p in players.items():
    p["v5_current_prior_boxes"]=sum(any(str(r["id"])==pid for r in g["players"]) for g in current_pre)
    p["v5_current_team_prior_boxes"]=sum(any(str(r["id"])==pid and str(r["team"])==p["team_id"] for r in g["players"]) for g in current_pre)
raw_current={};raw_old={};events={};byday={}
for folder,records in ((cache/"current_scoreboards",raw_current),(cache/"prior_scoreboards",raw_old)):
    for f in sorted(folder.glob("*.json")):
        raw=json.loads(f.read_text());date=dt.datetime.strptime(f.stem,"%Y%m%d").date()
        if folder.name=="current_scoreboards" and date>asof.date()-dt.timedelta(days=1):continue
        for g in extract_events(raw):
            if folder.name=="current_scoreboards":
                if date<=prior_bound:
                    events[g["game_id"]]={"completed":g["completed"],"provider_day":str(date)}
            if g["completed"] and datetime_utc(g["start_utc"])<asof:records[g["game_id"]]=g
        if folder.name=="current_scoreboards" and date<=prior_bound:
            reg=[e for e in raw.get("events",[]) if str((e.get("season") or {}).get("type"))=="2"]
            byday[str(date)]={"regular_events":len(reg),"completed":sum(bool((((e.get("competitions") or [{}])[0].get("status") or e.get("status") or {}).get("type") or {}).get("completed")) for e in reg)}
cache_match=Counter();cache_by_team=defaultdict(Counter);missing=[]
for g in current_pre:
    gid=str(g["game_id"]);ev=events.get(gid)
    if ev:status="cached_final" if ev["completed"] else "cached_nonfinal"
    else:
        date=str(datetime_utc(g["date"]).astimezone(ET).date())
        status="game_absent_from_existing_day_cache" if date in byday else "day_cache_missing"
    cache_match[status]+=1
    for team in (g["home"]["id"],g["away"]["id"]):cache_by_team[str(team)][status]+=1
    if status!="cached_final":missing.append({"game_id":gid,"date":g["date"],"away_id":g["away"]["id"],"home_id":g["home"]["id"],"status":status})
old_selected=[];old_boxes={};old_check={"restored_cache_key":os.environ.get("RESTORED_CACHE_KEY"),"current_day_files":len(byday),"current_games_raw_complete_before_asof":len(raw_current),"prior_games_raw_complete_before_asof":len(raw_old),"v5_current_game_reconciliation":dict(cache_match),"v5_current_game_reconciliation_by_team":{k:dict(v) for k,v in cache_by_team.items()},"missing_game_examples":missing[:25],"per_day":byday}
try:
    old_selected,_=select_recent_games(list(raw_old.values()),list(raw_current.values()),asof)
    for g in old_selected:
        f=cache/"verified_boxes"/(g["game_id"]+".json")
        if f.is_file():
            try:old_boxes[g["game_id"]]=parse_final_boxscore(json.loads(f.read_text()),g["game_id"],(g["home_id"],g["away_id"]))[0]
            except (ValueError,KeyError,TypeError):pass
    h=source_hash([{"id":g["game_id"],"start":g["start_utc"]} for g in old_selected])
    old_check.update({"selected_sha256":h,"matches_original_history_hash":h==v3["prior_game_id_sha256"],"summary":history_summary(old_selected,old_boxes)})
except ValueError as e:old_check["reconstruction_error"]=str(e)
def player_counts(box,ids):
    rows=[r for gid in ids for r in box.get(gid,[])]
    return {pid:{"total":sum(str(r["player_id"])==pid for r in rows),"current_team":sum(str(r["player_id"])==pid and str(r["team_id"])==p["team_id"] for r in rows)} for pid,p in players.items()}
for pid,n in player_counts(old_boxes,[g["game_id"] for g in old_selected]).items():players[pid]["restored_cache_v3_counts"]=n
result={"schema":"NBA_V3_HISTORY_DIAGNOSTIC_V1","original_forecast_at":v3["generated_at_utc"],"original_selected_sha256":v3["prior_game_id_sha256"],"original_v3_game_count":v3["historical_source_games"],"original_v3_box_count":v3["historical_source_boxes"],
    "original_utc_day_limit":str(asof.date()-dt.timedelta(days=1)),"correct_prior_eastern_day_limit":str(prior_bound),"original_v5_training_games":v5.get("v5_training_games"),
    "v5_pinned_prior_and_current_files":v5_summary(prior_v5+current_v5),"v5_pinned_current_through_prior_eastern_date":v5_summary(current_pre),"cache_audit":old_check,"players":players,
    "note":"Retrospective source diagnostic; recovered cache may not be exact original cache. Do not use to certify old predictions."}
(out/"v3_history_audit.json").write_text(json.dumps(result,indent=2))
print("NBA_V3_LOADER_CACHE_DIAGNOSTIC "+json.dumps({**result,"cache_audit":{k:v for k,v in old_check.items() if k!="per_day" and k!="missing_game_examples"}},separators=(",",":")),flush=True)
try:
    selected,boxes,meta,missing=collect_v3_history(asof.date(),cache,asof_utc=asof)
    result["fixed_reconstruction"]={"summary":meta["history_summary"],"current_scoreboard":meta["current_scoreboard"],"box_source_counts":meta["box_source_counts"],"missing":missing,"freshness":meta["freshness"],"reconstructed_history_sha256":source_hash([{"id":g["game_id"],"start":g["start_utc"]} for g in selected])}
    current_ids=[g["game_id"] for g in selected if cut(g["start_utc"]) and datetime_utc(g["start_utc"]).date()>=dt.date(2026,10,20)]
    for pid,n in player_counts(boxes,[g["game_id"] for g in selected]).items():players[pid]["fixed_v3_selected_counts"]=n
    for pid,n in player_counts(boxes,current_ids).items():players[pid]["fixed_v3_current_selected_counts"]=n
    histories,team_games,first,last,_=compile_histories(selected,boxes)
    restored=[]
    for g in v3["games"]:
        gid=str(g["game_id"])
        other=next((x for x in v5["games"] if str(x["game_id"])==gid),None)
        if not other:continue
        existing={(str(r["team_id"]),str(r["player_id"])) for r in g["rows"]}
        v5_only={(str(r["team_id"]),str(r["player_id"])):r for r in other["rows"] if (str(r["team_id"]),str(r["player_id"])) not in existing}
        for team,roster in g["source_roster"].items():
            team=str(team);ids={str(r["player_id"]) for r in roster}
            subset={key:rows for key,rows in histories.items() if key[1] in ids}
            ledger={}
            role_pool(team,subset,team_games,first,last,ids,asof_utc=asof.isoformat(),tipoff_utc=g["tipoff_utc"],eligibility_audit=ledger)
            for r in roster:
                pid=str(r["player_id"])
                if (team,pid) not in v5_only:continue
                all_played=[(g,p) for g in current_pre for p in g["players"] if str(p["id"])==pid and float(p["min"])>0]
                selected_ids={x["game_id"] for x in selected}
                verified_ids=set(boxes)
                inside=[(x,p) for x,p in all_played if str(x["game_id"]) in selected_ids]
                outside=[(x,p) for x,p in all_played if str(x["game_id"]) not in selected_ids]
                by_team=Counter(str(p["team"]) for x,p in all_played)
                item={"player":r["player"],"player_id":pid,"game_id":gid,"old_prior_boxes":r["prior_box_games"],"repaired_history_gate":ledger.get(pid),
                      "full_current_played_games":len(all_played),"full_current_by_team":dict(by_team),"played_in_selected_window":len(inside),
                      "played_in_quarantined_games":sum(str(x["game_id"]) not in verified_ids for x,p in inside),
                      "played_outside_selected_window":len(outside),"outside_dates":[x["date"] for x,p in outside],
                      "last_played_date":max((x["date"] for x,p in all_played),default=None)}
                restored.append(item)
                if pid in players:players[pid]["repaired_role_gate"]=ledger.get(pid)
    result["role_gate_replay"]={"v5_only_identities":len(restored),"now_eligible_without_injury_override":sum((r["repaired_history_gate"] or {}).get("reason")=="ELIGIBLE_ROLE_POOL" for r in restored),"rows":restored}
    malformed={}
    for gid in missing:
        raw=fetch_summary(gid);bad=[]
        for t in (raw.get("boxscore") or {}).get("players",[]):
            for group in t.get("statistics",[]):
                labels=group.get("labels") or group.get("names") or []
                for a in group.get("athletes",[]):
                    vals=a.get("stats") or []
                    fields={label:value for label,value in zip(labels,vals) if str(value)=="--"}
                    if fields:bad.append({"player":(a.get("athlete") or {}).get("displayName"),"team":(t.get("team") or {}).get("id"),"fields":fields,"minutes":dict(zip(labels,vals)).get("MIN"),"didNotPlay":a.get("didNotPlay"),"active":a.get("active"),"full_stats":dict(zip(labels,vals))})
        malformed[gid]=bad
    result["malformed_final_box_fields"]=malformed
except Exception as e:result["fixed_reconstruction_error"]=repr(e)
(out/"v3_history_audit.json").write_text(json.dumps(result,indent=2))
print("NBA_V3_LOADER_FIXED_DIAGNOSTIC "+json.dumps({"fixed":result.get("fixed_reconstruction"),"error":result.get("fixed_reconstruction_error"),"players":players,"role_gate_replay":result.get("role_gate_replay"),"malformed_final_box_fields":result.get("malformed_final_box_fields")},separators=(",",":")),flush=True)
if result.get("fixed_reconstruction_error"):raise RuntimeError(result["fixed_reconstruction_error"])
