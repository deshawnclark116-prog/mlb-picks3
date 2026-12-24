"""Research-only V3 history collection. Do not mutate legacy cache or lower player history floor."""
from __future__ import annotations
import concurrent.futures,datetime as dt,hashlib,json
from collections import Counter,defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo
from nba.nba_v1_team_model import UTC,datetime_utc,date_range,get_scoreboard,extract_events,ingest
from nba.nba_v1_player_model import fetch_summary,parse_final_boxscore
from nba.nba_v2_rolling_predictions import SEASON_START,select_recent_games
from nba.nba_v2_firstseen_player_opening import PREVIOUS_HISTORY_START,PREVIOUS_HISTORY_END,HISTORY_GAMES_PER_TEAM
ET=ZoneInfo("America/New_York")
TERMINAL_SKIP={"STATUS_POSTPONED","STATUS_CANCELED","STATUS_CANCELLED"}
def prior_eastern_day(asof):
    return asof.astimezone(ET).date()-dt.timedelta(days=1)
def scoreboard_pending(blob):
    if not isinstance(blob,dict) or not isinstance(blob.get("events"),list):
        raise ValueError("NBA_FIXED_BAD_SCOREBOARD")
    pending=[]
    for e in blob["events"]:
        if str((e.get("season") or {}).get("type"))!="2":continue
        comp=(e.get("competitions") or [{}])[0] or {}
        typ=((comp.get("status") or e.get("status") or {}).get("type") or {})
        if not typ.get("completed") and typ.get("name") not in TERMINAL_SKIP:
            pending.append(str(e.get("id")))
    return pending
def collect_complete_current(first,last,root,asof,fetcher=get_scoreboard):
    root.mkdir(parents=True,exist_ok=True);days=list(date_range(first,last));data={};need=[]
    # This namespace is populated ONLY from previous Eastern dates; old raw
    # early-evening caches are never carried into it.
    for day in days:
        f=root/(day.strftime("%Y%m%d")+".json")
        try:
            doc=json.loads(f.read_text())
            raw=doc["raw"];captured=datetime_utc(doc["retrieved_at_utc"])
            if doc["schema"]!="NBA_COMPLETE_EASTERN_SCOREBOARD_CACHE_V1" or doc["provider_day"]!=str(day) or captured.astimezone(ET).date()<=day or scoreboard_pending(raw):
                raise ValueError("refresh pending or premature scoreboard")
            data[str(day)]=raw
        except (OSError,ValueError,KeyError,TypeError):need.append(day)
    def retrieve(day):
        tag,raw=fetcher(day)
        if tag!=str(day):raise ValueError("NBA_FIXED_SCOREBOARD_DATE_MISMATCH")
        pending=scoreboard_pending(raw)
        if pending:raise ValueError("NBA_FIXED_PRIOR_DAY_GAMES_NOT_FINAL:"+str(day)+":"+str(pending))
        wrapped={"schema":"NBA_COMPLETE_EASTERN_SCOREBOARD_CACHE_V1","provider_day":str(day),
                 "retrieved_at_utc":dt.datetime.now(UTC).isoformat(),"raw":raw}
        path=root/(day.strftime("%Y%m%d")+".json");tmp=path.with_suffix(".tmp")
        tmp.write_text(json.dumps(wrapped,separators=(",",":")));tmp.replace(path)
        return str(day),raw
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        for tag,raw in ex.map(retrieve,need):data[tag]=raw
    records={};day_details={}
    expected_year=first.year+1
    for day in days:
        raw=data[str(day)]
        regular=[e for e in raw["events"] if str((e.get("season") or {}).get("type"))=="2"]
        for e in regular:
            if str((e.get("season") or {}).get("year"))!=str(expected_year):
                raise ValueError("NBA_FIXED_WRONG_OR_MISSING_SEASON_YEAR:"+str(day)+":"+str(e.get("id")))
        extracted=extract_events(raw)
        day_details[str(day)]={"regular_events":len(regular),"completed_regular_events":sum(bool((((e.get("competitions") or [{}])[0].get("status") or e.get("status") or {}).get("type") or {}).get("completed")) for e in regular),"eligible_completed_games":sum(g["completed"] for g in extracted)}
        for g in extracted:
            if not g["completed"]:continue
            if datetime_utc(g["start_utc"])>=asof:raise ValueError("NBA_FIXED_FUTURE_HISTORY")
            gid=g["game_id"]
            if gid in records and records[gid]!=g:raise ValueError("NBA_FIXED_SCOREBOARD_CONFLICT")
            records[gid]=g
    selected=sorted(records.values(),key=lambda g:(g["start_utc"],g["game_id"]))
    return selected,{"first_provider_day":str(first),"last_provider_day":str(last),"cached_days":len(days)-len(need),"refetched_days":len(need),"games":len(selected),"season_end_year":expected_year,"per_provider_day":day_details}
def verify_box(raw,g):
    header=raw.get("header") or {};comps=header.get("competitions") or []
    if len(comps)!=1 or not (comps[0].get("status") or {}).get("type",{}).get("completed"):
        raise ValueError("NBA_FIXED_SUMMARY_NOT_FINAL")
    advertised=str(header.get("id") or comps[0].get("id") or "")
    if advertised!=str(g["game_id"]):raise ValueError("NBA_FIXED_SUMMARY_ID_MISMATCH")
    players,_=parse_final_boxscore(raw,g["game_id"],(g["home_id"],g["away_id"]))
    for team,score in ((g["home_id"],g["home_points"]),(g["away_id"],g["away_points"])):
        rows=[r for r in players if r["team_id"]==team]
        if len(rows)<5 or sum(r["points"] for r in rows)!=score:
            raise ValueError("NBA_FIXED_INCOMPLETE_FINAL_BOX")
    return players
def load_fixed_boxes(games,new,legacy,fetcher=fetch_summary):
    new.mkdir(parents=True,exist_ok=True);box={};fail={};sources=Counter()
    def get(g):
        gid=g["game_id"]
        for directory,label in ((new,"verified_v1_cache"),(legacy,"validated_legacy_box_cache")):
            f=directory/(gid+".json")
            try:
                raw=json.loads(f.read_text());players=verify_box(raw,g)
                if directory!=new:(new/(gid+".json")).write_text(json.dumps(raw,separators=(",",":")))
                return gid,players,label,None
            except (OSError,ValueError,TypeError,KeyError):pass
        try:
            raw=fetcher(gid);players=verify_box(raw,g)
            (new/(gid+".json")).write_text(json.dumps(raw,separators=(",",":")))
            return gid,players,"fresh_final_summary",None
        except Exception as e:return gid,None,"failed",str(e)
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        for gid,players,label,error in ex.map(get,games):
            sources[label]+=1
            if error:fail[gid]=error
            else:box[gid]=players
    return box,fail,dict(sources)
def history_summary(games,boxes):
    """Actual selected game/box dates and row volume, not assumed window."""
    def stats(gs):
        dates=[str(g["day_utc"]) for g in gs]
        return {"min_game_date_utc":min(dates,default=None),"max_game_date_utc":max(dates,default=None),"distinct_game_dates":len(set(dates)),"games":len(gs),
                "played_box_rows":sum(len(boxes.get(g["game_id"],[])) for g in gs)}
    dates=[g for g in games if g["game_id"] in boxes]
    current=[g for g in dates if dt.date.fromisoformat(g["day_utc"])>=SEASON_START]
    by=defaultdict(list)
    for g in games:
        for t in (g["home_id"],g["away_id"]):by[t].append(g)
    return {"selected":stats(games),"verified":stats(dates),"current_verified":stats(current),
            "team_selected":{k:len(v) for k,v in sorted(by.items())},
            "team_verified":{k:sum(g["game_id"] in boxes for g in v) for k,v in sorted(by.items())}}
def freshness_gate(current,selected,boxes,missing):
    """Check season identity separately from retrieval and report all missing teams."""
    current_ids={g["game_id"] for g in current}
    old=[g["game_id"] for g in selected if g["game_id"] not in current_ids]
    if old:raise ValueError("NBA_FIXED_NON_CURRENT_SEASON_SELECTION:"+str(old))
    by=defaultdict(list)
    for g in sorted(current,key=lambda x:(x["start_utc"],x["game_id"])):
        for t in (g["home_id"],g["away_id"]):by[t].append(g)
    team={}
    for t,seq in sorted(by.items()):
        verified=[g for g in seq if g["game_id"] in boxes]
        last=verified[-1] if verified else None
        lag=sum(last is None or (g["start_utc"],g["game_id"])>(last["start_utc"],last["game_id"]) for g in seq)
        team[t]={"latest_completed_game_id":seq[-1]["game_id"],"latest_completed_utc":seq[-1]["start_utc"],
                 "latest_verified_game_id":last["game_id"] if last else None,"latest_verified_utc":last["start_utc"] if last else None,
                 "completed_games_since_latest_verified":lag,"alert":lag>1}
    quarantine=[{"game_id":g["game_id"],"home_id":g["home_id"],"away_id":g["away_id"],
                 "home":g.get("home"),"away":g.get("away"),"start_utc":g["start_utc"],"reason":missing[g["game_id"]]}
                for g in selected if g["game_id"] in missing]
    return {"current_season_share":len([gid for gid in boxes if gid in current_ids])/len(boxes) if boxes else 0,
            "all_selected_current_season":not old,"max_team_lag_completed_games":max((r["completed_games_since_latest_verified"] for r in team.values()),default=None),
            "teams":team,"quarantined_games":quarantine,"quarantined_team_ids":sorted({t for q in quarantine for t in (q["home_id"],q["away_id"])}),
            "status":"ALERT" if any(r["alert"] for r in team.values()) else "PASS"}
def collect_v3_history(asof_day,cache_root,*,asof_utc,per_team=HISTORY_GAMES_PER_TEAM):
    if asof_utc.tzinfo is None or asof_utc.astimezone(UTC).date()!=asof_day:raise ValueError("NBA_FIXED_ASOF_MISMATCH")
    last=prior_eastern_day(asof_utc)
    old,oldreceipt=ingest(PREVIOUS_HISTORY_START,PREVIOUS_HISTORY_END,cache_root/"prior_scoreboards")
    current,receipt=collect_complete_current(SEASON_START,last,cache_root/"current_scoreboards_complete_et_v1",asof_utc)
    selected,team=select_recent_games(old,current,asof_utc,per_team)
    boxes,missing,sources=load_fixed_boxes(selected,cache_root/"verified_boxes_complete_et_v1",cache_root/"verified_boxes")
    if len(boxes)/len(selected)<.95:raise ValueError("NBA_FIXED_VERIFIED_BOX_COVERAGE:"+str(len(boxes))+"/"+str(len(selected)))
    freshness=freshness_gate(current,selected,boxes,missing)
    return selected,boxes,{"freshness":freshness,"history_source":"COMPLETE_PREVIOUS_EASTERN_DAYS_NEW_CACHE_V1","prior_scoreboard":oldreceipt,
        "current_scoreboard":receipt,"team_games":team,"box_source_counts":sources,"history_summary":history_summary(selected,boxes)},missing
