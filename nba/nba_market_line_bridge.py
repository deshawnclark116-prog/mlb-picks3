"""NBA market-line shadow bridge. No network or persistence at import.
Old rankers are immutable. The history and factorized heads predict one
threshold; tail-mass reweighting is a NEW, unvalidated distribution extension.
Book prices never enter the prediction distribution, only the selection policy.
"""
from __future__ import annotations
import collections, datetime as dt, json, math
from nba.nba_parallel_shadow_live import utc,sha,canonical,TRAIN_REF
from nba.nba_v5_official_injuries import abbr
from nba.nba_jan1_completed_audit import name
from nba.nba_sports_game_odds_adapter import STATS,decimal,exact_offer

POLICY={"version":"NBA_RANK6_MKT_V2_SHADOW_20270102","p_cond_min":.60,
        "p_play_min":.90,"p_market_min":.40,"p_market_max":.62,"edge_min":.04,
        "max_player":1,"max_market":2,"top_k":4,"book":"draftkings",
        "main_half_lines_only":True,"quote_age_minutes":15,"source_age_minutes":30,
        "selection":"history_blend_tail_reweight_v1; conditional edge descending; factorized disagreement tiebreak",
        "windows_minutes":{"early":[105,135],"late":[15,30]},
        "research_only":True,"not_bets":True}
HASH=sha(canonical(POLICY))
def prob(x):
    x=float(x)
    if not math.isfinite(x) or not 0<=x<=1:raise ValueError("invalid probability")
    return x
def cdf_of(row):
    if row.get("mean_basis")!="CONDITIONAL_ON_PLAYING":raise ValueError("not conditional")
    lat=row["cdf_lattice"]
    if lat.get("step")!=1 or not isinstance(lat["cdf"],list) or not lat["cdf"]:raise ValueError("invalid lattice")
    c=tuple(prob(v) for v in lat["cdf"])
    if any(b<a for a,b in zip(c,c[1:])):raise ValueError("nonmonotone CDF")
    # Current V5 emits integer support starting at 0; trailing omitted values are 1.
    if lat.get("start",0)!=0:raise ValueError("unknown origin")
    return c+(1.,) if c[-1]!=1 else c
def pmf(c):
    return tuple(b-a for a,b in zip((0.,)+tuple(c[:-1]),c))
def reweight(c,k,q):
    """Reweight the two disjoint regions without inventing a new count shape.
    Result is coherent, matches the original one-rung conditional q exactly,
    and retains V5's relative mass within each region. Degenerate incompatible
    anchors are rejected, never given artificial support.
    """
    if type(k)!=int or not 0<k<=len(c):raise ValueError("invalid anchor")
    q=prob(q); base=1-c[k-1]
    if base in (0.,1.):
        if abs(q-base)>1e-10:raise ValueError("degenerate anchor")
        return c
    a=(1-q)/(1-base);b=q/base
    return tuple(min(1.,max(0.,a*v if i<k else 1-q+b*(v-c[k-1]))) for i,v in enumerate(c[:-1]))+(1.,)
def line_threshold(line):
    if isinstance(line,bool):raise ValueError("invalid line")
    x=float(line)
    if not math.isfinite(x) or x<.5 or x%1!=.5:raise ValueError("not half line")
    return int(x+.5)
def over(c,line):
    k=line_threshold(line)
    return 1-c[k-1] if k<=len(c) else 0.
def bind(source_bytes,parent,source_ref):
    if sha(source_bytes)!=parent["source_document_sha256"] or source_ref!=parent["source_git_sha"]:raise ValueError("wrong source version")
    if parent["model_git_sha"]!=TRAIN_REF:raise ValueError("wrong challenger model")
    if not utc(parent["source_forecast_at"])<=utc(parent["generated_at_utc"])<utc(parent["tipoff_utc"]):raise ValueError("post-tip parent")
    doc=json.loads(source_bytes);games=[g for g in doc["games"] if str(g["game_id"])==parent["game_id"]]
    if len(games)!=1:raise ValueError("ambiguous game")
    g=games[0]
    if sha(canonical(g))!=parent["source_sha256"] or utc(g["forecast_at_utc"])!=utc(parent["source_forecast_at"]) or utc(g["tipoff_utc"])!=utc(parent["tipoff_utc"]):raise ValueError("source game mismatch")
    idx={}
    for r in g["rows"]:
        key=str(r["player_id"]),r["market"]
        if key in idx:raise ValueError("duplicate source row")
        idx[key]=r
    out=[];seen=set()
    for r in parent["rows"]:
        if not r["eligible"]:continue
        key=str(r["pid"]),r["market"]
        if key in seen:raise ValueError("duplicate parent row")
        seen.add(key);s=idx[key]
        if str(s["team_id"])!=str(r["team"]) or s["player"]!=r["player"] or abs(float(s["mean"])-r["raw_mean"])>1e-9:raise ValueError("source player mismatch")
        c=cdf_of(s);p=prob(r["original_p_active"]);pp=prob(r["estimated_p_active"]);k=r["threshold"]
        if abs(p-prob(s["p_active"]))>1e-9 or abs(over(c,k-.5)*p-r["V5"])>1e-8 or pp<=0:raise ValueError("anchor disagreement")
        f=prob(r["factorized"]/pp);h=prob(r["history_blend"]/pp)
        out.append(dict(pid=key[0],market=key[1],team=str(r["team"]),player=r["player"],
             original_threshold=k,p_play=pp,p_play_v5=p,minutes=s["minutes_mean"],status=s.get("reported_status"),
             starter_evidence=s.get("starter_evidence"),v5=c,factorized=reweight(c,k,f),history_blend=reweight(c,k,h),
             source_anchor_p=f,history_anchor_p=h,uncertainty_proxy=r["uncertainty_proxy"]))
    return g,out
def match_event(g,events,historical=False):
    """Known, canonical team aliases are used only with exact home/away and UTC.
    No fuzzy identity or time tolerance. Returns explicit failure reason."""
    good=[];same_teams=0;same_time=0
    for e in events:
        try:
            st=e["status"]
            if e["leagueID"]!="NBA" or e["type"]!="match" or st.get("cancelled") is True:continue
            if historical:
                if st["finalized"] is not True or st["ended"] is not True:continue
            elif st["started"] is not False or st["ended"] is not False:continue
            tm={}
            for side in ("home","away"):
                t=e["teams"][side];label=t["names"]["long"]
                if not abbr(label) or abbr(label)!=abbr(g[side]):break
                tm[str(g[side+"_id"])]=t["teamID"]
            time=utc(st["startsAt"])==utc(g["tipoff_utc"])
            same_time+=time
            if len(tm)!=2 or len(set(tm.values()))!=2:continue
            same_teams+=1
            if time:good.append((e,tm))
        except (KeyError,TypeError,ValueError,AttributeError):continue
    if len(good)==1:return good[0],None
    if len(good)>1:return None,"DUPLICATE_EVENT"
    return None,"TEAM_MATCH_TIME_CONFLICT" if same_teams else "TIME_MATCH_TEAM_CONFLICT" if same_time else "NO_EVENT_MATCH"
def player_index(e):
    idx=collections.defaultdict(list)
    for pid,p in e.get("players",{}).items():
        if p.get("playerID")==pid and p.get("teamID") and p.get("name"):
            idx[p["teamID"],name(p["name"])].append(pid)
    return idx
def main_quote(e,pid,market,historical=False,captured=None,decision=None):
    stat=STATS[market];oq=[]
    for side in ("over","under"):
        o=e.get("odds",{}).get(f"{stat}-{pid}-game-ou-{side}")
        if not isinstance(o,dict) or tuple(o.get(k) for k in ("statID","statEntityID","periodID","betTypeID","sideID"))!=(stat,pid,"game","ou",side):return None,"MISSING_ODD_SIDE"
        b=o.get("byBookmaker",{}).get(POLICY["book"])
        if not isinstance(b,dict):return None,"MISSING_BOOK"
        oq.append((o,b))
    vals=[]
    for o,b in oq:
        try:
            line=float(b["closeOverUnder" if historical else "overUnder"]);line_threshold(line)
            if historical:price=decimal(b["closeOdds"]);stamp=None
            else:
                if b.get("available") is not True:return None,"UNAVAILABLE"
                offer=exact_offer(o,POLICY["book"],line)
                if offer is None:return None,"CONFLICTING_OFFER"
                price,stamp=offer
            vals.append((line,price,stamp))
        except (KeyError,TypeError,ValueError,OverflowError):return None,"INVALID_OR_INTEGER_LINE"
    a,b=vals
    if a[0]!=b[0]:return None,"MISMATCHED_SIDE_LINES"
    if not historical:
        if captured is None or decision is None or not max(a[2],b[2])<=captured<=decision<utc(e["status"]["startsAt"]):return None,"INVALID_QUOTE_TIMING"
        if decision-min(a[2],b[2])>dt.timedelta(minutes=15) or abs((a[2]-b[2]).total_seconds())>300:return None,"STALE_OR_ASYNC_QUOTE"
    over_imp,under_imp=1/a[1],1/b[1];vig=over_imp+under_imp-1
    if not 0<=vig<=.30:return None,"INVALID_VIG"
    return dict(line=a[0],over_decimal=a[1],under_decimal=b[1],p_market_over=over_imp/(over_imp+under_imp),vig=vig,
                over_quote_utc=a[2].isoformat() if a[2] else None,under_quote_utc=b[2].isoformat() if b[2] else None),None
def price_rows(g,rows,event,cross,historical=False,captured=None,decision=None):
    idx=player_index(event);counts=collections.Counter();result=[]
    for r in rows:
        pp=idx.get((cross.get(r["team"]),name(r["player"])),[])
        if len(pp)!=1:counts["PLAYER_IDENTITY_UNMATCHED"]+=1;continue
        q,reason=main_quote(event,pp[0],r["market"],historical,captured,decision)
        if q is None:counts[reason]+=1;continue
        vals={x:over(r[x],q["line"]) for x in ("v5","factorized","history_blend")}
        result.append({**{k:v for k,v in r.items() if k not in vals},**q,
                       "p_over_v5":vals["v5"],"p_over_factorized":vals["factorized"],"p_over_history_blend":vals["history_blend"]})
        counts["PRICED"]+=1
        if line_threshold(q["line"])==r["original_threshold"]:counts["PRICED_AT_ORIGINAL_RUNG"]+=1
    assert sum(n for k,n in counts.items() if k!="PRICED_AT_ORIGINAL_RUNG")==len(rows)
    return result,dict(counts)
def select(rows,status):
    candidates=[]
    for r in rows:
        if r["p_play"]<POLICY["p_play_min"] or status.get(r["pid"]) not in ("AVAILABLE","PROBABLE","UNLISTED_NOT_CERTIFIED"):continue
        for side in ("OVER","UNDER"):
            p=r["p_over_history_blend"] if side=="OVER" else 1-r["p_over_history_blend"]
            q=r["p_market_over"] if side=="OVER" else 1-r["p_market_over"]
            if p<POLICY["p_cond_min"] or not POLICY["p_market_min"]<=q<=POLICY["p_market_max"] or p-q<POLICY["edge_min"]:continue
            candidates.append(dict(pid=r["pid"],market=r["market"],line=r["line"],side=side,p_hit_if_play=p,p_play=r["p_play"],
                p_market=q,edge=p-q,status=status[r["pid"]],disagreement=abs(r["p_over_history_blend"]-r["p_over_factorized"])))
    out=[];players=set();markets=collections.Counter()
    for r in sorted(candidates,key=lambda x:(-x["edge"],x["disagreement"],-x["p_hit_if_play"],x["pid"],x["market"],x["side"])):
        if r["pid"] in players or markets[r["market"]]>=POLICY["max_market"]:continue
        out.append(r);players.add(r["pid"]);markets[r["market"]]+=1
        if len(out)==POLICY["top_k"]:break
    return dict(selections=out,selected=len(out),unfilled=POLICY["top_k"]-len(out),eligible_direction_count=len(candidates))
def strict_window(t,tip):
    minutes=(tip-t).total_seconds()/60
    return next((k for k,(a,b) in POLICY["windows_minutes"].items() if a<=minutes<=b),None)
def settle(actual,played,line,side):
    k=line_threshold(line)
    if played is False:return "VOID_DNP",None
    if played is not True or type(actual) not in (int,float) or not math.isfinite(actual) or actual<0 or actual%1:return "UNRESOLVED",None
    if side not in ("OVER","UNDER"):raise ValueError("unknown side")
    hit=actual>=k
    return "PLAYED",int(hit if side=="OVER" else not hit)

def private_receipt(source_bytes,parent,source_ref,provider_bytes,report,report_hash,team_ids,captured,decision,authorization_ref,allowed):
    """Private caller must provide actual receipt/clock and authorized storage.
    Never call with retrospective provider data; no public output permitted.
    Clock/persistence acknowledgment still required for prospective credit.
    """
    import re
    from nba.nba_ranker6_conviction import status_map
    if not authorization_ref or authorization_ref not in allowed:raise ValueError("missing internal authorization")
    tip=utc(parent["tipoff_utc"]);window=strict_window(decision,tip)
    if window is None or not utc(parent["generated_at_utc"])<=captured<=decision<tip or decision-utc(parent["source_forecast_at"])>dt.timedelta(minutes=30):raise ValueError("outside fresh pre-tip window")
    if report.get("schema")!="NBA_OFFICIAL_INJURY_OBSERVATION_V1" or not re.fullmatch("[0-9a-f]{64}",report_hash):raise ValueError("missing fresh official report")
    pub=utc(report["source_report"]["published_at_utc"]);req=utc(report["request_started_utc"]);end=utc(report["retrieval_completed_utc"])
    if not pub<=req<=end<=decision or decision-pub>dt.timedelta(minutes=30) or parent["game_id"] not in report["pregame_games_at_completion"] or report["certified_active_roster"] is not False:raise ValueError("stale official report")
    g,rows=bind(source_bytes,parent,source_ref);p=json.loads(provider_bytes)
    if p.get("success") is not True or not isinstance(p.get("data"),list):raise ValueError("invalid quote source")
    event,reason=match_event(g,p["data"])
    if not event:raise ValueError(reason)
    e,cross=event;priced,counts=price_rows(g,rows,e,cross,False,captured,decision)
    status=status_map(rows,report,team_ids);result=select(priced,status)
    return dict(schema=POLICY["version"],rank_parameters_sha256=HASH,window=window,
        game_id=parent["game_id"],source_forecast_at_utc=parent["source_forecast_at"],tipoff_utc=parent["tipoff_utc"],
        decision_at_utc=decision.isoformat(),quote_retrieved_at_utc=captured.isoformat(),
        source_sha256=parent["source_sha256"],parent_sha256=sha(canonical(parent)),quote_sha256=sha(provider_bytes),
        official_report_sha256=report_hash,authorization_ref=authorization_ref,certified_active_roster=False,
        needs_verified_pre_tip_persistence=True,not_production=True,not_bets=True,
        coverage=counts,candidate_count=len(rows),priced_count=len(priced),provider_private=True,
        prices_and_probabilities=priced,selection=result)
