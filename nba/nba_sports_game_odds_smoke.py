"""One-shot authenticated NBA odds transport. No live call at import, retry,
pagination, scheduled polling, quote persistence, or credential output.
Only the explicitly enabled trusted main-branch workflow may make a smoke call.
Production/private capture must be wired separately after rights and identities.
"""
from __future__ import annotations
import argparse, datetime as dt, json, math, os, urllib.error, urllib.parse, urllib.request
from nba.nba_sports_game_odds_adapter import STATS, decimal, exact_offer
from nba.nba_parallel_shadow_live import utc

BASE="https://api.sportsgameodds.com/v2"
MAX_BYTES=12*1024*1024
BOOK="draftkings" # fixed before seeing prices, not odds-shopping
RESERVE_MONTH=100
WINDOWS=("per-second","per-minute","per-hour","per-day","per-month")
class SafeFailure(Exception):
    def __init__(self,status): super().__init__(status);self.status=status
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def get_json(path,key,params=None):
    if path not in ("/account/usage","/events"):raise SafeFailure("INVALID_ENDPOINT")
    u=BASE+path
    if params:u+="?"+urllib.parse.urlencode(params)
    request=urllib.request.Request(u,headers={"X-Api-Key":key,"Accept":"application/json","User-Agent":"PropEdgeResearchSmoke/1.0"})
    try:
        with urllib.request.build_opener(NoRedirect()).open(request,timeout=25) as response:
            if response.status!=200:raise SafeFailure("HTTP_"+str(response.status))
            raw=response.read(MAX_BYTES+1)
    except urllib.error.HTTPError as e:
        raise SafeFailure("HTTP_"+str(e.code)) from None
    except (urllib.error.URLError,TimeoutError,OSError):
        raise SafeFailure("TRANSPORT_ERROR") from None
    if len(raw)>MAX_BYTES:raise SafeFailure("RESPONSE_TOO_LARGE")
    try: payload=json.loads(raw)
    except (ValueError,UnicodeError):raise SafeFailure("INVALID_JSON") from None
    if not isinstance(payload,dict) or payload.get("success") is not True:raise SafeFailure("PROVIDER_REJECTED")
    return payload

def counter(d,old,new,unlimited=False):
    a=d.get(old);b=d.get(new)
    if a is not None and b is not None and a!=b:raise SafeFailure("QUOTA_SCHEMA_CONFLICT")
    v=b if b is not None else a
    if unlimited and v=="unlimited":return v
    if type(v) is not int or v<0:raise SafeFailure("QUOTA_UNKNOWN")
    return v

def limits(payload):
    d=payload.get("data")
    if not isinstance(d,dict) or d.get("isActive") is not True:raise SafeFailure("INACTIVE_OR_UNKNOWN_KEY")
    # Never return key ID, customer ID, email, or arbitrary response fields.
    tier=d.get("tier")
    if tier!="amateur":raise SafeFailure("NOT_VERIFIED_AMATEUR_TIER")
    rl=d.get("rateLimits")
    if not isinstance(rl,dict):raise SafeFailure("QUOTA_UNKNOWN")
    out={}
    for name in WINDOWS:
        z=rl.get(name)
        if not isinstance(z,dict):raise SafeFailure("QUOTA_UNKNOWN")
        rmax=counter(z,"max-requests","maxRequestsPerInterval",True)
        emax=counter(z,"max-entities","maxEntitiesPerInterval",True)
        rnow=None if rmax=="unlimited" else counter(z,"current-requests","currentIntervalRequests")
        enow=None if emax=="unlimited" else counter(z,"current-entities","currentIntervalEntities")
        out[name]={"requests_max":rmax,"requests_used":rnow,"entities_max":emax,"entities_used":enow}
    # Require observed finite monthly entitlement: no guess about unlimited/billing.
    if out["per-month"]["entities_max"]=="unlimited":raise SafeFailure("MONTHLY_CAP_NOT_VERIFIED")
    return out

def permits_one(q):
    for name,z in q.items():
        # Avoid exceeding any provider request/objects cap, even short windows.
        if z["requests_max"]!="unlimited" and z["requests_max"]-z["requests_used"]<1:return False
        reserve=RESERVE_MONTH if name=="per-month" else 0
        if z["entities_max"]!="unlimited" and z["entities_max"]-z["entities_used"]<1+reserve:return False
    return True

def stamp(t):return t.astimezone(dt.timezone.utc).isoformat().replace("+00:00","Z")

def event_params(t):
    return {"leagueID":"NBA","type":"match","started":"false","ended":"false","cancelled":"false","oddsAvailable":"true",
            "startsAfter":stamp(t),"startsBefore":stamp(t+dt.timedelta(hours=48)),"limit":"1","bookmakerID":BOOK,
            "includeAltLines":"true"}

def inspect_event(payload,request_at,captured_at):
    # Only report transport/schema readiness, not event IDs, prices, lines,
    # player names, probabilities, provider body, or account identifiers.
    data=payload.get("data")
    if not isinstance(data,list) or len(data)>1:raise SafeFailure("UNEXPECTED_EVENT_COUNT")
    if not data:return {"event_returned":False,"eligible_pregame":False,"supported_market_schema":False,"book_two_sided_fresh_half_line":False}
    e,=data
    try:
        s=e["status"];start=utc(s["startsAt"])
        eligible=e["leagueID"]=="NBA" and e["type"]=="match" and s["started"] is False and s["ended"] is False and s.get("cancelled") is not True and request_at<=captured_at<start
        odds=e["odds"]
        # Explicit player entity only: no name inference or team props.
        players=e.get("players")
        if not isinstance(players,dict) or not isinstance(odds,dict):raise SafeFailure("EVENT_SCHEMA_UNVERIFIED")
        pairs={}
        for oid,o in odds.items():
            if not isinstance(o,dict):continue
            p=o.get("statEntityID");stat=o.get("statID");side=o.get("sideID")
            if p not in players or stat not in STATS.values() or side not in ("over","under") or o.get("periodID")!="game" or o.get("betTypeID")!="ou":continue
            if oid!=f"{stat}-{p}-game-ou-{side}":continue
            pairs.setdefault((stat,p),{})[side]=o
        valid=False
        if eligible:
            for pp in pairs.values():
                if set(pp)!={"over","under"}:continue
                entry=pp["over"].get("byBookmaker",{}).get(BOOK,{})
                opts=[entry,*entry.get("altLines",[])] if isinstance(entry,dict) else []
                for option in opts:
                    try:
                        line=float(option["overUnder"])
                        if line<.5 or not math.isfinite(line) or line%1!=.5:continue
                        a=exact_offer(pp["over"],BOOK,line);b=exact_offer(pp["under"],BOOK,line)
                        if a is None or b is None:continue
                        if max(a[1],b[1])>captured_at or captured_at-min(a[1],b[1])>dt.timedelta(minutes=15):continue
                        if abs((a[1]-b[1]).total_seconds())>300:continue
                        vig=1/a[0]+1/b[0]-1
                        if 0<=vig<=.30:valid=True;break
                    except (KeyError,ValueError,TypeError,OverflowError,AttributeError):continue
                if valid:break
        return {"event_returned":True,"eligible_pregame":eligible,"supported_market_schema":bool(pairs),"book_two_sided_fresh_half_line":valid}
    except (KeyError,ValueError,TypeError,AttributeError,OverflowError):raise SafeFailure("EVENT_SCHEMA_UNVERIFIED") from None

def run(key,enabled,transport=get_json,clock=lambda:dt.datetime.now(dt.timezone.utc)):
    report={"mode":"ONE_SHOT_SHADOW_CONNECTIVITY_ONLY","status":"DISABLED","provider":"SportsGameOdds","requests_attempted":0,
            "odds_event_requests_attempted":0,"raw_data_persisted":False,"production_changed":False,"recurring_collection_enabled":False}
    if not enabled:return report
    if not key:report["status"]="MISSING_GITHUB_SECRET";return report
    try:
        report["requests_attempted"]+=1
        q=limits(transport("/account/usage",key))
        report["authenticated"]=True;report["tier"]="amateur";report["quota"]=q
        if not permits_one(q):report["status"]="AUTH_OK_QUOTA_GUARD";return report
        t=clock();report["requests_attempted"]+=1;report["odds_event_requests_attempted"]+=1
        payload=transport("/events",key,event_params(t));end=clock()
        report.update(inspect_event(payload,t,end))
        report["status"]="AUTH_OK_ODDS_SCHEMA_CHECKED" if report["event_returned"] else "AUTH_OK_NO_UPCOMING_EVENT"
    except SafeFailure as e:report["status"]=e.status
    except Exception:report["status"]="UNEXPECTED_FAILURE_REDACTED"
    return report

def main():
    p=argparse.ArgumentParser();p.add_argument("--one-shot",action="store_true");a=p.parse_args()
    report=run(os.environ.get("SPORTSGAMEODDS_API_KEY",""),a.one_shot and os.environ.get("SPORTSGAMEODDS_ENABLE_ONE_SHOT")=="true")
    print("SGO_SMOKE",json.dumps(report,sort_keys=True))
    return 0 if report["status"] in ("AUTH_OK_ODDS_SCHEMA_CHECKED","AUTH_OK_NO_UPCOMING_EVENT","AUTH_OK_QUOTA_GUARD","DISABLED") else 2
if __name__=="__main__":raise SystemExit(main())
