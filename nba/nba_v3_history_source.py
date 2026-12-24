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
    records={}
    for day in days:
        for g in extract_events(data[str(day)]):
            if not g["completed"]:continue
            if datetime_utc(g["start_utc"])>=asof:raise ValueError("NBA_FIXED_FUTURE_HISTORY")
            gid=g["game_id"]
            if gid in records and records[gid]!=g:raise ValueError("NBA_FIXED_SCOREBOARD_CONFLICT")
            records[gid]=g
    selected=sorted(records.values(),key=lambda g:(g["start_utc"],g["game_id"]))
    return selected,{"first_provider_day":str(first),"last_provider_day":str(last),"cached_days":len(days)-len(need),"refetched_days":len(need),"games":len(selected)}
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
def collect_v3_history(asof_day,cache_root,*,asof_utc,per_team=HISTORY_GAMES_PER_TEAM):
    if asof_utc.tzinfo is None or asof_utc.astimezone(UTC).date()!=asof_day:raise ValueError("NBA_FIXED_ASOF_MISMATCH")
    last=prior_eastern_day(asof_utc)
    old,oldreceipt=ingest(PREVIOUS_HISTORY_START,PREVIOUS_HISTORY_END,cache_root/"prior_scoreboards")
    current,receipt=collect_complete_current(SEASON_START,last,cache_root/"current_scoreboards_complete_et_v1",asof_utc)
    selected,team=select_recent_games(old,current,asof_utc,per_team)
    boxes,missing,sources=load_fixed_boxes(selected,cache_root/"verified_boxes_complete_et_v1",cache_root/"verified_boxes")
    if len(boxes)/len(selected)<.95:raise ValueError("NBA_FIXED_VERIFIED_BOX_COVERAGE:"+str(len(boxes))+"/"+str(len(selected)))
    return selected,boxes,{"history_source":"COMPLETE_PREVIOUS_EASTERN_DAYS_NEW_CACHE_V1","prior_scoreboard":oldreceipt,
        "current_scoreboard":receipt,"team_games":team,"box_source_counts":sources,"history_summary":history_summary(selected,boxes)},missing
