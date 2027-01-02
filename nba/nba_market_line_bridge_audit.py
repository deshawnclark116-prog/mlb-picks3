"""Bounded January 1 feasibility check of the exact archived distributions.
Historical provider closes are never prospective receipts. Only engineering
coverage and failure counts are logged; no prices, player IDs or model scores.
"""
import argparse,collections,datetime as dt,json,os
from pathlib import Path
from nba.nba_market_line_bridge import bind,match_event,price_rows, settle, POLICY
from nba.nba_ranker5_excess import read_parent
from nba.nba_jan1_completed_audit import GIDS,START,END
from nba.nba_sports_game_odds_smoke import get_json,limits,SafeFailure,RESERVE_MONTH
SOURCE_REF="8a7950263730e0995d237f3e92bdf9b2509162e0"
def source_games(source,ledger):
    raw=Path(source).read_bytes();out=[];n=0
    for gid in GIDS:
        p,h=read_parent(Path(ledger),gid)
        if p is None:raise ValueError("unverified frozen source receipt")
        g,rows=bind(raw,p,SOURCE_REF);out.append((g,rows));n+=len(rows)
    if n!=241:raise ValueError("row conservation")
    return out
def audit(games,key,enabled,transport=get_json):
    s=dict(mode="HISTORICAL_ENGINEERING_COVERAGE_ONLY",status="DISABLED",frozen_distributions=sum(len(r) for _,r in games),
          no_prospective_credit=True,raw_provider_data_persisted=False,requests=0,recurring_enabled=False)
    if not enabled:return s
    if not key:s["status"]="MISSING_SECRET";return s
    try:
        s["requests"]+=1;q=limits(transport("/account/usage",key));n=len(games)
        for w,v in q.items():
            if v["requests_max"]!="unlimited" and v["requests_max"]-v["requests_used"]<1:raise SafeFailure("QUOTA_GUARD")
            if v["entities_max"]!="unlimited" and v["entities_max"]-v["entities_used"]<n+(RESERVE_MONTH if w=="per-month" else 0):raise SafeFailure("QUOTA_GUARD")
        s["monthly_objects_before"]=q["per-month"]["entities_used"]
        s["requests"]+=1
        doc=transport("/events",key,{"leagueID":"NBA","type":"match","started":"true","ended":"true","finalized":"true","cancelled":"false",
                 "startsAfter":START,"startsBefore":END,"limit":str(n),"bookmakerID":POLICY["book"],"includeOpenCloseOdds":"true","includeOpposingOdds":"true"})
        events=doc.get("data")
        if not isinstance(events,list) or len(events)>n:raise SafeFailure("UNEXPECTED_EVENT_COUNT")
        c=collections.Counter();event_reasons=collections.Counter();s["events_returned"]=len(events);s["games_matched"]=0
        for g,rows in games:
            match,reason=match_event(g,events,True)
            if not match:event_reasons[reason]+=1;c["EVENT_UNMATCHED"]+=len(rows);continue
            e,cross=match;s["games_matched"]+=1
            priced,counts=price_rows(g,rows,e,cross,True)
            c.update(counts)
        if sum(v for k,v in c.items() if k!="PRICED_AT_ORIGINAL_RUNG")!=s["frozen_distributions"]:raise SafeFailure("ROW_CONSERVATION")
        s.update(status="HISTORICAL_MARKET_LINE_COVERAGE_CHECKED",coverage=dict(c),event_failure_reasons=dict(event_reasons))
    except SafeFailure as e:s["status"]=e.status
    except Exception:s["status"]="UNEXPECTED_REDACTED_FAILURE"
    return s
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--source",required=True);p.add_argument("--ledger",required=True);p.add_argument("--provider",action="store_true");a=p.parse_args()
    games=source_games(a.source,a.ledger)
    print("FROZEN_DISTRIBUTIONS_VERIFIED",sum(len(r) for _,r in games))
    s=audit(games,os.environ.get("SPORTSGAMEODDS_API_KEY",""),a.provider and os.environ.get("SPORTSGAMEODDS_ENABLE_MARKET_BRIDGE")=="true")
    print("NBA_MARKET_BRIDGE_QA",json.dumps(s,sort_keys=True))
    return 0 if s["status"] in ("DISABLED","HISTORICAL_MARKET_LINE_COVERAGE_CHECKED") else 2
if __name__=="__main__":raise SystemExit(main())
