"""Offline SportsGameOdds V2 normalizer. No HTTP requests, keys, plans or credits.
Never persist provider data publicly. Require explicit authorized internal-use
reference and independently reviewed event/player identity crosswalk before
any real input. Synthetic test fixtures only until a key/storage path exists.
"""
import json,math,re
from nba.nba_parallel_shadow_live import sha,utc
from nba.nba_ranker5_excess import market_quote
STATS={"points":"points","rebounds":"rebounds","assists":"assists","three_pointers_made":"threePointersMade"}
def decimal(american):
    if not isinstance(american,str) or not re.fullmatch(r"[+-]\d+",american):raise ValueError("invalid American odds")
    n=int(american)
    if abs(n)<100:raise ValueError("invalid American odds")
    return 1+n/100 if n>0 else 1+100/abs(n)
def exact_offer(odds,book,line):
    if odds.get("started") is not False or odds.get("ended") is not False:return None
    b=odds.get("byBookmaker",{}).get(book)
    if not isinstance(b,dict):return None
    options=[b,*b.get("altLines",[])]
    hits=[]
    for x in options:
        try:
            if x.get("available") is not True or float(x["overUnder"])!=line:continue
            hits.append((decimal(x["odds"]),utc(x["lastUpdatedAt"])))
        except (KeyError,TypeError,ValueError):continue
    # Multiple conflicting same-book/same-line observations are not guessed.
    u=set(hits)
    return next(iter(u)) if len(u)==1 else None
def normalize(raw,parent,row,crosswalk,book,capture,decision,authorization_ref,allowed):
    """Normalize one candidate to a two-sided exact-book envelope. Input bytes
    and capture timestamp must originate from authorized private capture.
    A caller must select a fixed bookmaker without shopping by model outcome.
    Event/player mapping is explicit and independently verified; no fuzzy names.
    """
    try:
        if not authorization_ref or authorization_ref not in allowed or not book:return None
        if capture>decision:return None
        x=crosswalk[parent["game_id"]]
        evidence=x["identity_evidence_sha256"]
        if not isinstance(evidence,str) or not re.fullmatch(r"[0-9a-f]{64}",evidence):return None
        pid=str(row["pid"]);mapped=x["players"][pid]
        if not mapped or not isinstance(mapped,str) or list(x["players"].values()).count(mapped)!=1:return None
        if not isinstance(x["event_id"],str) or not x["event_id"]:return None
        payload=json.loads(raw)
        if payload.get("success") is not True or not isinstance(payload.get("data"),list):return None
        matches=[e for e in payload["data"] if e.get("eventID")==x["event_id"]]
        if len(matches)!=1:return None
        e=matches[0];st=e["status"]
        if e["leagueID"]!="NBA" or e["type"]!="match" or st["started"] is not False or st["ended"] is not False:return None
        if st.get("cancelled") is True or utc(st["startsAt"])!=utc(parent["tipoff_utc"]):return None
        if e["teams"]["home"]["teamID"]!=x["home_team_id"] or e["teams"]["away"]["teamID"]!=x["away_team_id"]:return None
        if x["home_team_id"]==x["away_team_id"]:return None
        if row["market"] not in STATS or type(row["threshold"]) is not int or row["threshold"]<=0:return None
        line=row["threshold"]-.5;stat=STATS[row["market"]];odds=e["odds"]
        o=odds[f"{stat}-{mapped}-game-ou-over"];u=odds[f"{stat}-{mapped}-game-ou-under"]
        for event_odds,s in [(o,"over"),(u,"under")]:
            if event_odds.get("statID")!=stat or event_odds.get("statEntityID")!=mapped or event_odds.get("periodID")!="game" or event_odds.get("betTypeID")!="ou" or event_odds.get("sideID")!=s:return None
        ov=exact_offer(o,book,line);un=exact_offer(u,book,line)
        if ov is None or un is None:return None
        if max(ov[1],un[1])>capture:return None
        if abs((ov[1]-un[1]).total_seconds())>300:return None
        q=dict(provider="SportsGameOdds",authorization_ref=authorization_ref,game_id=parent["game_id"],player_id=pid,market=row["market"],
            provider_event_id=x["event_id"],provider_player_id=mapped,book=book,line=line,over_decimal=ov[0],under_decimal=un[0],
            over_quote_utc=ov[1].isoformat(),under_quote_utc=un[1].isoformat(),quote_utc=min(ov[1],un[1]).isoformat(),captured_utc=capture.isoformat(),
            event_start_utc=st["startsAt"],source_sha256=sha(raw),identity_evidence_sha256=evidence)
        return q if market_quote(q,row,parent,decision,allowed) is not None else None
    except (TypeError,KeyError,ValueError,OverflowError,AttributeError):return None
