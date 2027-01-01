"""Separate fifth NBA ranking policy, not a new probability model.
Frozen Jan 1 before Jan 2 prospective start. Parent forecasts and existing four
policies never modified. Empirical baseline is illustrative, NOT a market quote.
All stats are integer milestone events conditional on participation. A DNP is
not an under: full-intent hit probabilities for both sides sum to P(play).
"""
from __future__ import annotations
import argparse,collections,datetime as dt,hashlib,json,math,statistics,sys
from pathlib import Path
from nba.nba_parallel_shadow_live import UTC,ET,TRAIN_REF,COHORT,utc,now,canonical,sha,fetch_schedule,exclusive
POLICY=dict(version="NBA_RANK5_EXCESS_V1_20270102",start_et="2027-01-02",top_k=4,
    max_market=2,max_player=1,lambda_uncertainty=.5,positive_score_only=True,
    trailing_played=12,peer_min=20,player_prior_strength=8,role_bins=[15,25,35],
    base_mode="EMPIRICAL_PLAYED_ROLE_SHRUNK",selection_basis="conditional_on_playing",
    under_rule="P(X<K|play), never DNP as under",market_mode="SEPARATE_IF_AUTHORIZED",
    competitive_market_band=[.4,.65],same_source_path=True)
PARAM_HASH=sha(canonical(POLICY))
MARKETS={"points","rebounds","assists","three_pointers_made"}
def pcheck(p):
    p=float(p)
    if not math.isfinite(p) or not 0<=p<=1:raise ValueError("invalid probability")
    return p
def role(m):
    return sum(m>=x for x in POLICY["role_bins"])
def past(pool,cut):
    return [z for z in pool if z["day"]<=cut][-POLICY["trailing_played"]:]
def baselines(hist,cut):
    by_market=collections.defaultdict(list);by_player={}
    for (pid,m),records in hist.items():
        if m not in MARKETS:continue
        h=past(records,cut)
        if not h:continue
        by_player[str(pid),m]=h
        for z in h:
            v=float(z["actual"])
            minute=float(z["minutes"])
            if not math.isfinite(v) or not math.isfinite(minute) or v<0 or minute<0:raise ValueError("invalid historical stats")
            by_market[m].append((str(pid),role(minute),v))
    return by_player,by_market
def empirical(index,pid,m,k):
    by_player,by_market=index
    h=by_player.get((pid,m),[])
    bin_=role(statistics.median(float(z["minutes"]) for z in h)) if h else None
    peer=[v for p,b,v in by_market[m] if p!=pid and (bin_ is None or b==bin_)]
    fallback=False
    if len(peer)<POLICY["peer_min"]:
        peer=[v for p,b,v in by_market[m] if p!=pid];fallback=True
    if len(peer)<POLICY["peer_min"]:return None
    n=len(h);hits=sum(float(x["actual"])>=k for x in h)
    peer_hits=sum(x>=k for x in peer)
    q=(peer_hits+.5)/(len(peer)+1)
    b=(hits+POLICY["player_prior_strength"]*q)/(n+POLICY["player_prior_strength"])
    return dict(p_base_over=b,player_n=n,player_hits=hits,peer_n=len(peer),peer_hits=peer_hits,
                role_bin=bin_,fallback_all_roles=fallback or bin_ is None,
                baseline_kind=POLICY["base_mode"])
def market_quote(quote,row,parent,decision,allowed):
    """Normalized, independently ID-matched price envelope; not a network adapter.
    Provider authorization must be explicitly configured; no inferred sides."""
    if not quote or not allowed:return None
    try:
        if quote["authorization_ref"] not in allowed or quote["game_id"]!=parent["game_id"] or str(quote["player_id"])!=str(row["pid"]) or quote["market"]!=row["market"]:return None
        if float(quote["line"])!=float(row["threshold"])-.5:return None
        if not quote["book"] or not quote["provider"] or not quote["provider_event_id"] or not quote["provider_player_id"]:return None
        if not isinstance(quote["source_sha256"],str) or len(quote["source_sha256"])!=64 or any(c not in "0123456789abcdef" for c in quote["source_sha256"]):return None
        observation=utc(quote["quote_utc"]);capture=utc(quote["captured_utc"]);tip=utc(parent["tipoff_utc"])
        if not observation<=capture<=decision<tip or decision-observation>dt.timedelta(minutes=15):return None
        if utc(quote["event_start_utc"])!=tip:return None
        over,under=float(quote["over_decimal"]),float(quote["under_decimal"])
        if not all(math.isfinite(v) and v>1 for v in (over,under)):return None
        a,b=1/over,1/under;vig=a+b-1
        if not 0<=vig<=.30:return None
        return dict(p_base_over=a/(a+b),baseline_kind="AUTHORIZED_NO_VIG_MARKET",vig=vig,quote=quote)
    except (KeyError,TypeError,ValueError,OverflowError):return None
def candidate(row,baseline):
    if baseline is None:return []
    pa=pcheck(row["estimated_p_active"]);full=pcheck(row["factorized"])
    if not pa>0 or full>pa+1e-10:raise ValueError("factorized probability not <= P(play)")
    qo=min(1.,full/pa);u=float(row["uncertainty_proxy"])
    if not math.isfinite(u) or u<0:raise ValueError("invalid uncertainty proxy")
    conditional_proxy=min(1.,u/pa)
    b=pcheck(baseline["p_base_over"]);r=[]
    for side,q,pbase in (("OVER",qo,b),("UNDER",1-qo,1-b)):
        excess=q-pbase;score=excess-POLICY["lambda_uncertainty"]*conditional_proxy
        r.append(dict(pid=str(row["pid"]),player=row["player"],team=str(row["team"]),market=row["market"],
            threshold=int(row["threshold"]),line=int(row["threshold"])-.5,side=side,
            p_play=pa,p_hit_if_play=q,p_hit_full_intent=pa*q,p_dnp=1-pa,
            p_base_if_play=pbase,excess=excess,uncertainty_proxy_conditional=conditional_proxy,
            rank_score=score,baseline=baseline,
            competitive_market_band=POLICY["competitive_market_band"][0]<=pbase<=POLICY["competitive_market_band"][1] if baseline["baseline_kind"]=="AUTHORIZED_NO_VIG_MARKET" else None))
    return r
def select(rows):
    selected=[];players=set();markets=collections.Counter()
    for row in sorted(rows,key=lambda z:(-z["rank_score"],-z["p_hit_if_play"],z["pid"],z["market"],z["side"])):
        if row["rank_score"]<=0:continue
        if row["pid"] in players or markets[row["market"]]>=POLICY["max_market"]:continue
        selected.append(row);players.add(row["pid"]);markets[row["market"]]+=1
        if len(selected)==POLICY["top_k"]:break
    return selected
def settle(pick,final):
    """A terminal played outcome or explicit DNP, never infer from missing."""
    if not final or type(final.get("played")) is not bool:return {"status":"UNRESOLVED","played_only_hit":None,"full_intent_hit":None}
    if not final["played"]:return {"status":"VOID_DNP","played_only_hit":None,"full_intent_hit":0}
    x=final.get("actual")
    if x is None or not math.isfinite(float(x)) or float(x)<0:raise ValueError("invalid played outcome")
    hit=(float(x)>=pick["threshold"]) if pick["side"]=="OVER" else (float(x)<pick["threshold"])
    return {"status":"PLAYED","played_only_hit":int(hit),"full_intent_hit":int(hit)}
def composition(parent):
    matched=collections.defaultdict(lambda:dict(n=0,three_pm_one=0,three_pm_two=0,p=0.,p_play=0.,p_cond=0.,unc=0.))
    for r in parent["rows"]:
        if not r["eligible"]:continue
        a=matched[r["market"]];a["n"]+=1;a["p"]+=r["factorized"];a["p_play"]+=r["estimated_p_active"]
        a["p_cond"]+=r["factorized"]/r["estimated_p_active"];a["unc"]+=r["uncertainty_proxy"]
        if r["market"]=="three_pointers_made" and r["threshold"]==1:a["three_pm_one"]+=1
        if r["market"]=="three_pointers_made" and r["threshold"]==2:a["three_pm_two"]+=1
    return dict(matched)
def build(parent,index,decision,parent_hash,quote_by_key=None,allowed=(),posthoc=False,quotes_source_sha=None):
    if parent["cohort"]!=COHORT or parent["model_git_sha"]!=TRAIN_REF:raise ValueError("parent cohort/model mismatch")
    cut=parent["training_cutoff_date"]
    expected=(utc(parent["source_forecast_at"]).date()-dt.timedelta(days=2)).isoformat()
    if cut!=expected:raise ValueError("parent training cutoff mismatch")
    if not posthoc and not utc(parent["generated_at_utc"])<=decision<utc(parent["tipoff_utc"]):raise ValueError("non-pregame decision")
    if not posthoc and decision-utc(parent["source_forecast_at"])>dt.timedelta(minutes=30):raise ValueError("stale parent input")
    candidates=[];market_rows=[];uncovered=[];keys=set();eligible=0
    for r in parent["rows"]:
        if not r["eligible"]:continue
        pid,m,k=str(r["pid"]),r["market"],int(r["threshold"])
        if m not in MARKETS or k<=0 or k!=r["threshold"]:raise ValueError("invalid candidate")
        key=(pid,m,k)
        if key in keys:raise ValueError("duplicate parent key")
        keys.add(key);eligible+=1
        base=empirical(index,pid,m,k)
        if base is None:uncovered.append(list(key))
        candidates+=candidate(r,base)
        q=market_quote((quote_by_key or {}).get(key),r,parent,decision,allowed)
        market_rows+=candidate(r,q)
    if eligible*2!=len(candidates)+2*len(uncovered):raise ValueError("candidate conservation")
    return dict(policy=POLICY,rank_parameters_sha256=PARAM_HASH,parent_receipt_sha256=parent_hash,
        parent_model_git_sha=TRAIN_REF,parent_rank_parameters_sha256=parent["rank_parameters_sha256"],
        source_forecast_at_utc=parent["source_forecast_at"],source_git_sha=parent["source_git_sha"],
        parent_generated_at_utc=parent["generated_at_utc"],game_id=parent["game_id"],tipoff_utc=parent["tipoff_utc"],
        decision_at_utc=decision.isoformat(),training_cutoff_date=cut,
        cohort="POSTHOC_JAN01_ONLY" if posthoc else "PROSPECTIVE_EMPIRICAL_JAN02",
        official_report_published_at_utc=parent.get("official_report_published_at_utc"),
        official_report_source_sha256=parent.get("official_report_source_sha256"),
        certified_active_roster=parent.get("certified_active_roster",False),
        eligible_parent_rows=eligible,empirical_candidates=candidates,empirical_baseline_unavailable_keys=uncovered,
        empirical_selection=select(candidates),market_status="AUTHORIZED_QUOTES_AVAILABLE" if market_rows else "BLOCKED_NO_AUTHORIZED_QUOTES",
        market_candidates=market_rows,market_selection=select(market_rows),quotes_source_sha256=quotes_source_sha,
        original_composition=composition(parent),not_bets=True,not_production=True,
        closing_price_contract="separate immutable source observations; never amend decision receipt",
        settlement_contract="played_only DNP void; full_intent DNP loss for both sides; unresolved never zero")
def read_parent(root,gid):
    p=root/"receipts"/(gid+".json");f=root/"confirmations"/p.name
    if not p.is_file() or not f.is_file():return None,None
    raw=p.read_bytes();r=json.loads(raw);proof=json.loads(f.read_text())
    if r["game_id"]!=gid or proof["game_id"]!=gid or proof["receipt_sha256"]!=sha(raw) or proof["persisted_before_tip"] is not True or utc(proof["push_ack_at_utc"])>=utc(r["tipoff_utc"]):raise ValueError("parent durability mismatch")
    return r,sha(raw)
def run(a):
    output=Path(a.out);output.mkdir(parents=True,exist_ok=True);t=now();parent_root=Path(a.parent);ledger=Path(a.ledger)
    summary=dict(checked_at_utc=t.isoformat(),status="BLOCKED_NO_INPUTS",scheduled_games=None,states={},emitted=[],existing=[],market_status="BLOCKED_NO_AUTHORIZED_QUOTES",policy_hash=PARAM_HASH)
    try:
        posthoc=a.replay
        if not posthoc and t.astimezone(ET).date()<dt.date.fromisoformat(POLICY["start_et"]):
            summary["status"]="REGISTERED_NOT_STARTED"
        else:
            if posthoc:
                ids=["401910235","401910236","401910237","401910238","401910239","401910240"]
                events={gid:None for gid in ids}
            else:
                events,schedule_hash,_=fetch_schedule(t);summary["schedule_sha256"]=schedule_hash
            summary["scheduled_games"]=len(events)
            pending=[]
            for gid,e in events.items():
                if not posthoc and (ledger/"receipts"/(gid+".json")).exists():
                    fp=ledger/"receipts"/(gid+".json");proof=ledger/"confirmations"/fp.name
                    if not proof.is_file():summary["states"][gid]="BLOCKED_UNCONFIRMED";continue
                    conf=json.loads(proof.read_text());r=json.loads(fp.read_text())
                    if conf["receipt_sha256"]!=sha(fp.read_bytes()) or conf["persisted_before_tip"] is not True or utc(conf["push_ack_at_utc"])>=utc(r["tipoff_utc"]) or r["tipoff_utc"]!=e["tipoff_utc"] or r["rank_parameters_sha256"]!=PARAM_HASH:
                        summary["states"][gid]="BLOCKED_EXISTING_CONFLICT";continue
                    summary["states"][gid]="ALREADY_CAPTURED";summary["existing"].append(gid);continue
                if not posthoc and (e["state"]!="pre" or e["postponed"] or utc(e["tipoff_utc"])<=t):summary["states"][gid]="NOT_PREGAME";continue
                p,digest=read_parent(parent_root,gid)
                if not p:summary["states"][gid]="AWAITING_PARENT_RECEIPT";continue
                if not posthoc and p["tipoff_utc"]!=e["tipoff_utc"]:summary["states"][gid]="SCHEDULE_CONFLICT";continue
                if not posthoc and t-utc(p["source_forecast_at"])>dt.timedelta(minutes=30):summary["states"][gid]="STALE_PARENT";continue
                pending.append((gid,p,digest))
            if pending:
                sys.path.insert(0,str(Path(a.model).resolve()))
                import nba
                nba.__path__=[str(Path(a.model).resolve()/"nba"),*list(nba.__path__)]
                from nba.nba_four_market_shadow import historical
                hist,_,_=historical(Path(a.model)/"docs/nba_v5_archive/first",Path(a.model)/"docs/nba_v5_grades/first")
                indexes={}
                for gid,p,digest in pending:
                    cut=p["training_cutoff_date"]
                    if cut not in indexes:indexes[cut]=baselines(hist,cut)
                    decision=now()
                    if not posthoc and (utc(p["tipoff_utc"])-decision<dt.timedelta(minutes=2) or decision-utc(p["source_forecast_at"])>dt.timedelta(minutes=30)):
                        summary["states"][gid]="STALE_OR_LATE_AFTER_BASELINE";continue
                    r=build(p,indexes[cut],decision,digest,posthoc=posthoc)
                    exclusive(output/"receipts"/(gid+".json"),r);summary["emitted"].append(gid);summary["states"][gid]="POSTHOC_ONLY" if posthoc else "ACTIVE_EMITTED"
                    print("NBA_RANK5_GAME",json.dumps(dict(game_id=gid,eligible=r["eligible_parent_rows"],candidates=len(r["empirical_candidates"]),uncovered=len(r["empirical_baseline_unavailable_keys"]),selected=[dict(player=z["player"],market=z["market"],threshold=z["threshold"],side=z["side"],p_hit_if_play=z["p_hit_if_play"],p_base_if_play=z["p_base_if_play"],rank_score=z["rank_score"]) for z in r["empirical_selection"]])))
            if posthoc:
                if len(summary["emitted"])!=6:raise ValueError("Jan 1 frozen replay cohort incomplete")
                summary["status"]="POSTHOC_ONLY"
            elif summary["emitted"]:summary["status"]="ACTIVE_EMITTED"
            elif not events:summary["status"]="OFF_SLATE"
            elif len(summary["existing"])==len(events):summary["status"]="ACTIVE_ALREADY_CAPTURED"
            elif all(e["postponed"] for e in events.values()):summary["status"]="SLATE_POSTPONED"
            elif any("STALE" in v for v in summary["states"].values()):summary["status"]="STALE_FEED"
            summary["coverage_complete"]=len(summary["emitted"])+len(summary["existing"])==len(events)
    except Exception as ex:
        summary["status"]="BLOCKED_SOURCE_OR_VALIDATION";summary["error"]=type(ex).__name__+": "+str(ex)[:400]
    (output/"manifest.json").write_bytes(canonical(summary)+b"\n");print("NBA_RANK5_STATUS",json.dumps(summary,sort_keys=True))
    return 0 if summary["status"] in ("REGISTERED_NOT_STARTED","OFF_SLATE","SLATE_POSTPONED","ACTIVE_EMITTED","ACTIVE_ALREADY_CAPTURED","POSTHOC_ONLY") else 2
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for k in ("model","parent","ledger","out"):p.add_argument("--"+k,required=True)
    p.add_argument("--replay",action="store_true")
    raise SystemExit(run(p.parse_args()))
