"""Jan 1 completed-slate matched-key grade and bounded historical close check.
Prospective receipts are never rewritten. Rankers 5/6 are POSTHOC ONLY for Jan 1.
SportsGameOdds prices are queried only on trusted main, in RAM, max six events.
No provider payload, odds, player IDs, book line, or market receipt is published.
"""
from __future__ import annotations
import argparse,collections,datetime as dt,gzip,json,math,os,sys,unicodedata
from pathlib import Path
from nba.nba_parallel_shadow_live import utc,sha,canonical,TRAIN_REF
from nba.nba_ranker5_excess import read_parent,build,baselines,settle
from nba.nba_ranker6_conviction import rank6_from_rank5
from nba.nba_sports_game_odds_smoke import get_json,limits,SafeFailure,BOOK,RESERVE_MONTH
from nba.nba_sports_game_odds_adapter import STATS,decimal
GIDS=tuple(str(n) for n in range(401910235,401910241))
START="2027-01-01T05:00:00Z";END="2027-01-02T05:00:00Z"
def unique(rows,key):
    d={}
    for x in rows:
        k=key(x)
        if k in d:raise ValueError("duplicate source key")
        d[k]=x
    return d
def fkey(x):return str(x["player_id"]),x["market"]
def pkey(x):return str(x["pid"]),x["market"],int(x["threshold"])
def terminal(a,b):
    if a and b and (a["played"],a["actual"],a["minutes_actual"])!=(b["played"],b["actual"],b["minutes_actual"]):raise ValueError("final result disagreement")
    x=b or a
    if x is None or type(x["played"]) is not bool:return None
    if x["played"] and (not isinstance(x["actual"],(int,float)) or not math.isfinite(x["actual"]) or x["actual"]<0):raise ValueError("invalid actual")
    return x
def analyze(rows):
    c=collections.Counter(x["grade"]["status"] for x in rows)
    hits=sum(x["grade"]["played_only_hit"]==1 for x in rows)
    played=c["PLAYED"];dnp=c["VOID_DNP"];unresolved=c["UNRESOLVED"]
    assert played+dnp+unresolved==len(rows)
    return dict(n=len(rows),hits=hits,misses=played-hits,void=dnp,unresolved=unresolved,
        played_accuracy=hits/played if played else None,full_intent_rate=hits/(played+dnp) if played+dnp else None)
def score(pairs):
    if not pairs:return None
    vals=[(max(1e-9,min(1-1e-9,float(p))),int(y)) for p,y in pairs]
    return dict(n=len(vals),log_loss=sum(-y*math.log(p)-(1-y)*math.log(1-p) for p,y in vals)/len(vals),brier=sum((p-y)**2 for p,y in vals)/len(vals))
def name(s):
    # Exact case/diacritic/punctuation normalization; preserve suffix tokens.
    return "".join(c for c in unicodedata.normalize("NFKD",s).casefold() if c.isalnum())
def teammap(g,first,provider):
    # Direct crosswalk of the ESPN frozen game IDs to provider team IDs on
    # the same home/away full team names and identical event start.
    out={}
    for side in ("home","away"):
        team=provider["teams"][side];label=team["names"]["long"];es=first[side]
        if name(label)!=name(es):return None
        out[str(g[side+"_id"])]=team["teamID"]
    return out if len(out)==2 and len(set(out.values()))==2 else None
def matched_close(event,row,pp):
    """Retrospectively returned provider-reported close, never decision price."""
    key=f'{STATS[row["market"]]}-{pp}-game-ou-';line=row["threshold"]-.5
    sides=[]
    for side in ("over","under"):
        o=event.get("odds",{}).get(key+side)
        if not isinstance(o,dict) or (o.get("statID"),o.get("statEntityID"),o.get("periodID"),o.get("betTypeID"),o.get("sideID"))!=(STATS[row["market"]],pp,"game","ou",side):return None
        q=o.get("byBookmaker",{}).get(BOOK)
        if not isinstance(q,dict):return None
        opts=[q,*q.get("altLines",[])] if isinstance(q.get("altLines",[]),list) else [q]
        hits=set()
        for x in opts:
            try:
                if float(x["closeOverUnder"])==line:hits.add(decimal(x["closeOdds"]))
            except (TypeError,ValueError,KeyError,AttributeError):continue
        if len(hits)!=1:return None
        sides.append(next(iter(hits)))
    a,b=1/sides[0],1/sides[1]
    if not 0<=a+b-1<=.30:return None
    return a/(a+b)
def prepare(ledger,root,model=None):
    games=[];allrows=[];by=collections.defaultdict(list);pool_pairs=collections.defaultdict(list);daily={}
    if model:
        # Use exactly original frozen model history, never current graded outcomes.
        sys.path.insert(0,str(model.resolve()));import nba
        nba.__path__=[str(model.resolve()/"nba"),*list(nba.__path__)]
        from nba.nba_four_market_shadow import historical
        hist,_,_=historical(model/"docs/nba_v5_archive/first",model/"docs/nba_v5_grades/first")
        idx={}
    for gid in GIDS:
        p,digest=read_parent(ledger,gid)
        if p is None or p["model_git_sha"]!=TRAIN_REF or p["cohort"]!="NBA_FACTOR_RANK_V1_LATEST_FRESH_20270101" or not utc(p["source_forecast_at"])<=utc(p["generated_at_utc"])<utc(p["tipoff_utc"]):raise ValueError("no durable original parent")
        if not utc(START)<=utc(p["tipoff_utc"])<utc(END):raise ValueError("wrong local date")
        fps=[root/f"docs/nba_v5_grades/{k}/{gid}.json" for k in ("first","last")]
        f,l=[json.loads(x.read_text()) for x in fps]
        if f["game_id"]!=gid or l["game_id"]!=gid or f["kind"]!="first" or l["kind"]!="last":raise ValueError("wrong grade identity")
        fm,lm=[unique(z["rows"],fkey) for z in (f,l)]
        rm=unique(p["rows"],pkey)
        def grade(row,side="OVER"):
            return settle(dict(threshold=row["threshold"],side=side),terminal(fm.get(pkey(row)[:2]),lm.get(pkey(row)[:2])))
        game_rows=[]
        for row in p["rows"]:
            if not row["eligible"]:continue
            z={"row":row,"grade":grade(row)}
            game_rows.append(z);allrows.append(z)
            if z["grade"]["status"]!="UNRESOLVED":
                for k in ("V5","factorized","history","history_blend"):pool_pairs[k].append((row[k],z["grade"]["full_intent_hit"]))
        g={"gid":gid,"label":f["away"]+" @ "+f["home"],"parent":p,"first":f,"pool":game_rows,"proof_hash":digest,"grade_hashes":[sha(x.read_bytes()) for x in fps]}
        gz=root/f"docs/nba_v5_archive/last/{gid}.json.gz"
        doc=json.loads(gzip.decompress(gz.read_bytes()))
        matching=[z for z in doc["games"] if str(z["game_id"])==gid]
        if len(matching)!=1:raise ValueError("archived team identity conflict")
        g["team_source"]=matching[0];games.append(g)
        selections={}
        for key,keys in p["selection"].items():
            rows=[]
            for tup in keys:
                r=rm[tuple(tup)]
                rows.append(dict(row=r,side="OVER",grade=grade(r)))
            selections[key]=rows
        if model:
            cut=p["training_cutoff_date"]
            if cut not in idx:idx[cut]=baselines(hist,cut)
            # Reproduce the existing January 1 replay, not a new policy.
            t=dt.datetime.now(dt.timezone.utc);v=build(p,idx[cut],t,digest,posthoc=True)
            r6=rank6_from_rank5(v,sha(canonical(v)),t,posthoc=True)
            for key,rows in [("rank5_POSTHOC",v["empirical_selection"]),("rank6_POSTHOC",r6["unpriced_selection"])]:
                selections[key]=[dict(row=r,side=r["side"],grade=grade(r,r["side"])) for r in rows]
        g["selections"]=selections
        daily[gid]={"game":g["label"],"parent_receipt_sha256":digest,"grade_source_sha256":g["grade_hashes"],"summary":{k:analyze(a) for k,a in selections.items()}}
        for k,a in selections.items():by[k].extend(a)
    assert len(allrows)==241 and len(games)==6
    summary={k:analyze(a) for k,a in by.items()}
    assert all(summary[k]["n"]==24 for k in ("V5","raw","uncertainty","uncertainty_overlap"))
    return games,dict(date_et="2027-01-01",scope="frozen pregame selections, POSTHOC rank5/6 excluded from prospective",games=6,eligible=241,grade_pool=analyze(allrows),
                      summary=summary,game_detail=daily,full_intent_scores={k:score(a) for k,a in pool_pairs.items()})

def market_audit(games,key,enabled,transport=get_json):
    result=dict(mode="HISTORICAL_RETRIEVAL_ONLY",not_pregame_receipt=True,decision_time_prices_recovered=False,clv_available=False,
                recurring_collection_enabled=False,raw_provider_data_persisted=False,requests=0,event_calls=0,status="DISABLED")
    if not enabled:return result
    if not key:result["status"]="MISSING_GITHUB_SECRET";return result
    try:
        result["requests"]+=1;q=limits(transport("/account/usage",key))
        remain=q["per-month"]["entities_max"]-q["per-month"]["entities_used"]
        result["monthly_objects_before"]=q["per-month"]["entities_used"];result["monthly_cap"]=q["per-month"]["entities_max"]
        take=len(games)
        if remain<take+RESERVE_MONTH or any((z["requests_max"]!="unlimited" and z["requests_max"]-z["requests_used"]<1) or (z["entities_max"]!="unlimited" and z["entities_max"]-z["entities_used"]<take) for z in q.values()):
            result["status"]="QUOTA_GUARD";return result
        result["requests"]+=1;result["event_calls"]+=1
        raw=transport("/events",key,{"leagueID":"NBA","type":"match","started":"true","ended":"true","finalized":"true","cancelled":"false",
              "startsAfter":START,"startsBefore":END,"limit":str(take),"bookmakerID":BOOK,"includeOpenCloseOdds":"true","includeAltLines":"true"})
        data=raw.get("data")
        if not isinstance(data,list) or len(data)>take:raise SafeFailure("UNEXPECTED_EVENT_COUNT")
        result["events_returned"]=len(data);result["provider_filtered_notice_present"]=bool(raw.get("notice"))
        counts=collections.Counter();selection_counts=collections.Counter();comparison=collections.defaultdict(list)
        for g in games:
            p=g["parent"]
            matches=[]
            for e in data:
                try:
                    if e["leagueID"]!="NBA" or e["type"]!="match" or e["status"]["finalized"] is not True or e["status"]["ended"] is not True or utc(e["status"]["startsAt"])!=utc(p["tipoff_utc"]):continue
                    cross=teammap(g["team_source"],g["first"],e)
                    if cross:matches.append((e,cross))
                except (KeyError,ValueError,TypeError,AttributeError):continue
            if len(matches)!=1:continue
            counts["games_matched"]+=1;e,cross=matches[0]
            players=e.get("players",{});seen=collections.defaultdict(list)
            if not isinstance(players,dict):continue
            for pid,pl in players.items():
                try:
                    if pl["playerID"]!=pid:continue
                    seen[pl["teamID"],name(pl["name"])].append(pid)
                except (KeyError,TypeError,AttributeError):continue
            market={}
            for z in g["pool"]:
                r=z["row"];pid=seen.get((cross.get(str(r["team"])),name(r["player"])),[])
                if len(pid)!=1:continue
                counts["player_market_identity_rows"]+=1
                q=matched_close(e,r,pid[0])
                if q is None:continue
                counts["exact_two_sided_close_rows"]+=1
                market[pkey(r)]=q
                if z["grade"]["status"]=="PLAYED":
                    counts["matched_played_close_rows"]+=1
                    y=z["grade"]["played_only_hit"]
                    comparison["incumbent_conditional"].append((r["V5"]/r["original_p_active"],y))
                    comparison["factorized_conditional"].append((r["factorized"]/r["estimated_p_active"],y))
                    comparison["market_close_conditional"].append((q,y))
            for k,a in g["selections"].items():
                selection_counts[k]+=sum(pkey(z["row"]) in market for z in a)
        result.update(counts=dict(counts),selection_exact_close_coverage=dict(selection_counts),status="HISTORICAL_COVERAGE_CHECKED")
        # Only coverage is public. No provider raw prices or score/market
        # comparisons are written to public CI logs or artifacts.
    except SafeFailure as e:result["status"]=e.status
    except Exception:result["status"]="UNEXPECTED_REDACTED_FAILURE"
    return result

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--ledger",required=True);ap.add_argument("--root",default=".");ap.add_argument("--model");ap.add_argument("--market",action="store_true");a=ap.parse_args()
    games,report=prepare(Path(a.ledger),Path(a.root),Path(a.model) if a.model else None)
    print("NBA_JAN1_GRADE",json.dumps(report,sort_keys=True))
    if a.market:
        m=market_audit(games,os.environ.get("SPORTSGAMEODDS_API_KEY",""),os.environ.get("SPORTSGAMEODDS_ENABLE_HISTORICAL")=="true")
        print("NBA_JAN1_CLOSE_COVERAGE",json.dumps(m,sort_keys=True))
        if m["status"] not in ("HISTORICAL_COVERAGE_CHECKED","QUOTA_GUARD"):return 2
    return 0
if __name__=="__main__":raise SystemExit(main())
