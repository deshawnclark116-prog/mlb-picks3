"""Sixth NBA selection-only challenger. Jan 2+ strict parent/official-report gates.
Unpriced diagnostic and priced contest are separate; no empirical substitute for
market price. Do not mutate Ranker 5 or original projections.
"""
from __future__ import annotations
import argparse,collections,datetime as dt,json,math,statistics,sys,urllib.request
from pathlib import Path
from nba.nba_parallel_shadow_live import SOURCE_URL,ET,TRAIN_REF,utc,now,canonical,sha,schedule,exclusive
from nba.nba_v5_official_injuries import norm,abbr
from nba import nba_ranker5_excess as r5
POLICY=dict(version="NBA_RANK6_CONVICTION_V1_20270102",start_et="2027-01-02",p_hit_if_play_min=.62,
    p_play_min=.90,p_mkt_min=.40,p_mkt_max=.65,positive_market_excess_required=True,
    max_player=1,max_market=2,top_k=4,rank_basis="conditional_hit_probability_desc_uncertainty_tiebreak",
    status_deny=["OUT","DOUBTFUL","QUESTIONABLE","AMBIGUOUS"],source_age_max_minutes=30,
    report_age_max_minutes=30,prices_unavailable_mode="UNPRICED_DIAGNOSTIC_ONLY",market_mode="SEPARATE_AUTHORIZED",uncertainty_proxy_not_se=True)
HASH=sha(canonical(POLICY))
def safe_mean(x):return sum(x)/len(x) if x else None
def select(candidates,status,priced=False):
    out=[];players=set();markets=collections.Counter()
    for z in sorted(candidates,key=lambda a:(-a["p_hit_if_play"],a["uncertainty_proxy_conditional"],a["pid"],a["market"],a["side"])):
        if z["p_hit_if_play"]<POLICY["p_hit_if_play_min"] or z["p_play"]<POLICY["p_play_min"]:continue
        if status.get(z["pid"],"AMBIGUOUS") in POLICY["status_deny"]:continue
        if priced:
            if z["baseline"]["baseline_kind"]!="AUTHORIZED_NO_VIG_MARKET":continue
            if not POLICY["p_mkt_min"]<=z["p_base_if_play"]<=POLICY["p_mkt_max"] or z["p_hit_if_play"]<=z["p_base_if_play"]:continue
        if z["pid"] in players or markets[z["market"]]>=POLICY["max_market"]:continue
        out.append({**z,"official_status_at_decision":status[z["pid"]],"market_verified":priced})
        players.add(z["pid"]);markets[z["market"]]+=1
        if len(out)==POLICY["top_k"]:break
    return out
def read_resolved_report(root,gid,decision):
    # Persisted independent observations only. Use actual download completion.
    # Latest fresh same-event report; no prior-forecast timestamp substituted.
    valid=[]
    for f in sorted(root.glob("*.json"),reverse=True)[:32]:
        raw=f.read_bytes();d=json.loads(raw)
        if d.get("schema")!="NBA_OFFICIAL_INJURY_OBSERVATION_V1":continue
        source=d["source_report"];pub=utc(source["published_at_utc"]);completed=utc(d["retrieval_completed_utc"])
        if gid not in d.get("pregame_games_at_completion",[]):continue
        if not pub<=utc(d["request_started_utc"])<=completed<=decision:continue
        if decision-pub>dt.timedelta(minutes=POLICY["report_age_max_minutes"]):continue
        if d.get("certified_active_roster") is not False or source.get("absence_from_report_does_not_mean_healthy") is not True:continue
        valid.append((pub,completed,d,sha(raw)))
    if not valid:return None,None
    _,_,d,h=max(valid,key=lambda x:(x[0],x[1]));return d,h
def status_map(rows,report,team_ids):
    if len(team_ids)!=2 or len(set(team_ids.values()))!=2:raise ValueError("ambiguous schedule teams")
    matchteams=set(team_ids.values())
    by_name=collections.defaultdict(set)
    for z in rows:
        team=team_ids.get(str(z["team"]))
        if team is None:raise ValueError("candidate team outside exact schedule")
        by_name[team,norm(z["player"])].add(z["pid"])
    lookup=collections.defaultdict(set)
    for r in report["source_report"]["reports"]:
        if set(r["matchup"].split("@"))!=matchteams:continue
        lookup[r["team_abbr"],r["normalized_player"]].add(r["status"])
    out={}
    for key,pids in by_name.items():
        statuses=lookup.get(key,set())
        status="AMBIGUOUS" if len(pids)!=1 or len(statuses)>1 else next(iter(statuses),"UNLISTED_NOT_CERTIFIED")
        # Any unforeseen source status fails closed.
        if status not in set(POLICY["status_deny"])|{"AVAILABLE","PROBABLE","UNLISTED_NOT_CERTIFIED"}:status="AMBIGUOUS"
        for pid in pids:out[pid]=status
    return out
def live_schedule(t):
    day=t.astimezone(ET).date();url=SOURCE_URL+"?dates="+day.strftime("%Y%m%d")+"&limit=100"
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"PropEdgeRank6Shadow/1.0"}),timeout=25) as f:raw=f.read()
    payload=json.loads(raw);out=schedule(payload,day)
    for e in payload["events"]:
        c,=e["competitions"];team_ids={}
        for x in c["competitors"]:
            team=x["team"];a=abbr(team["displayName"])
            if not a or str(team["id"]) in team_ids:raise ValueError("unknown schedule team")
            team_ids[str(team["id"])]=a
        if len(team_ids)!=2:raise ValueError("invalid schedule team count")
        out[str(e["id"])]["teams"]=team_ids
    return out,sha(raw)
def rank6_from_rank5(p,digest,t,report=None,report_hash=None,team_ids=None,posthoc=False,authorized_market_candidates=()):
    if p["rank_parameters_sha256"]!=r5.PARAM_HASH or p["parent_model_git_sha"]!=TRAIN_REF:raise ValueError("incorrect Ranker 5 parent")
    if not posthoc:
        if p["cohort"]!="PROSPECTIVE_EMPIRICAL_JAN02" or not utc(p["decision_at_utc"])<=t<utc(p["tipoff_utc"]):raise ValueError("non-prospective Ranker 5")
        if t-utc(p["source_forecast_at_utc"])>dt.timedelta(minutes=30):raise ValueError("stale Ranker 5 source")
        if report is None:raise ValueError("missing official report")
    rows=p["empirical_candidates"]
    status={z["pid"]:"POSTHOC_NOT_CERTIFIED" for z in rows} if posthoc else status_map(rows,report,team_ids)
    # Only strict, separately authorized quote-normalized rows are admissible.
    # No empirical proxy can enter the competitive market cohort.
    priced=list(authorized_market_candidates)
    pick=select(rows,status);mpick=select(priced,status,True)
    return dict(schema=POLICY["version"],policy=POLICY,rank_parameters_sha256=HASH,
        cohort="POSTHOC_JAN01_DIAGNOSTIC_ONLY" if posthoc else "PROSPECTIVE_UNPRICED_CONVICTION_JAN02",
        game_id=p["game_id"],tipoff_utc=p["tipoff_utc"],decision_at_utc=t.isoformat(),
        parent_rank5_receipt_sha256=digest,parent_rank5_policy_sha256=r5.PARAM_HASH,parent_original_receipt_sha256=p["parent_receipt_sha256"],
        original_forecast_at_utc=p["source_forecast_at_utc"],official_injury_observation_sha256=report_hash,
        official_report_published_at_utc=report["source_report"]["published_at_utc"] if report else None,
        official_report_retrieval_completed_utc=report["retrieval_completed_utc"] if report else None,
        status_by_player=status,certified_active_roster=False,not_bets=True,not_production=True,
        unpriced_selection=pick,unpriced_selection_count=len(pick),unpriced_unfilled_slots=4-len(pick),
        market_status="AUTHORIZED_QUOTES_AVAILABLE" if priced else "BLOCKED_NO_AUTHORIZED_QUOTES",
        market_selection=mpick,market_selection_count=len(mpick),market_coverage=None if not priced else len(priced),
        rank5_band_counts=dict(collections.Counter(band(z["p_hit_if_play"]) for z in p["empirical_selection"])))
def band(p):
    return "lt_55" if p<.55 else "55_to_lt_62" if p<.62 else "ge_62"
def baseband(p):
    return "lt_45" if p<.45 else "45_to_55" if p<=.55 else "gt_55"
def audit(rows,hist,players):
    """One Over record per original eligible key, not twice per complement.
    Compare raw played rate to same-player all-appearance (DNP failure) rate,
    and actual-minute matched rate; purely diagnostic, never training changes.
    """
    by=collections.defaultdict(list);bad_h=set();audit_rows=[]
    for p in rows:
        cut=p["training_cutoff_date"]
        for z in p["empirical_candidates"]:
            if z["side"]!="OVER":continue
            pid,m,k=z["pid"],z["market"],z["threshold"];h=r5.past(hist.get((pid,m),[]),cut)
            for x in h:
                if float(x["actual_m"])<=0:bad_h.add((pid,m,x["game"]))
            complete=[x for x in players.get(pid,[]) if x["day"]<=cut][-12:]
            all_h={x["game"]:x for x in hist.get((pid,m),[]) if x["day"]<=cut}
            if complete and all(not x["played"] or x["game"] in all_h for x in complete):
                hp=[all_h[x["game"]] for x in complete if x["played"]];hit=sum(x["actual"]>=k for x in hp)
                uncond=hit/len(complete);played=hit/len(hp) if hp else None
            else:uncond=played=None
            target=statistics.median(x["minutes"] for x in h) if h else None
            matched=[x for x in h if target is not None and abs(x["actual_m"]-target)<=5 and x["actual_m"]>0]
            similar=sum(x["actual"]>=k for x in matched)/len(matched) if len(matched)>=3 else None
            raw=sum(x["actual"]>=k for x in h)/len(h) if h else None
            info=dict(market=m,pid=pid,game_id=p["game_id"],p_cond=z["p_hit_if_play"],base=z["p_base_if_play"],excess=z["excess"],p_play=z["p_play"],player_n=z["baseline"]["player_n"],
                role_fallback=z["baseline"]["fallback_all_roles"],raw_played=raw,all_appearance=uncond,played_same_appearance=played,similar_minutes=similar,similar_n=len(matched))
            audit_rows.append(info);by[m].append(info)
    def summary(a):
        pair=[z for z in a if z["all_appearance"] is not None and z["played_same_appearance"] is not None]
        sim=[z for z in a if z["similar_minutes"] is not None]
        own=[z for z in a if z["raw_played"] is not None]
        high=[z for z in a if z["p_play"]>=.90]
        return dict(n=len(a),p_cond=safe_mean([z["p_cond"] for z in a]),p_base=safe_mean([z["base"] for z in a]),mean_excess=safe_mean([z["excess"] for z in a]),
            positive_excess=sum(z["excess"]>0 for z in a),negative_excess=sum(z["excess"]<0 for z in a),p_play_ge_90_n=len(high),p_play_ge_90_mean_excess=safe_mean([z["excess"] for z in high]),
            base_buckets=dict(collections.Counter(baseband(z["base"]) for z in a)),raw_played_n=len(own),raw_played_mean=safe_mean([z["raw_played"] for z in own]),mean_base_on_raw_played_keys=safe_mean([z["base"] for z in own]),
            same_appearance_n=len(pair),raw_played_same_appearance=safe_mean([z["played_same_appearance"] for z in pair]),unconditional_same_appearance=safe_mean([z["all_appearance"] for z in pair]),
            similar_minutes_n=len(sim),similar_minutes_mean=safe_mean([z["similar_minutes"] for z in sim]),base_on_similar_keys=safe_mean([z["base"] for z in sim]),
            role_fallback_n=sum(z["role_fallback"] for z in a),player_history_n_mean=safe_mean([z["player_n"] for z in a]))
    return dict(overall=summary(audit_rows),by_market={m:summary(a) for m,a in by.items()},nonpositive_actual_minutes_played_source_keys=len(bad_h),raw_appearance_definition="same last 12 recorded appearances incl DNP",similar_minutes_definition="actual minutes within +/-5 of trailing projected-minute median; >=3 played samples",rank5_baseline_is_played_only=True)
def run(a):
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True);t=now()
    s=dict(status="BLOCKED_NO_INPUTS",market_status="BLOCKED_NO_AUTHORIZED_QUOTES",checked_at_utc=t.isoformat(),states={},emitted=[],existing=[],policy_hash=HASH)
    try:
        if a.replay:
            sys.path.insert(0,str(Path(a.model).resolve()));import nba;nba.__path__=[str(Path(a.model).resolve()/"nba"),*list(nba.__path__)]
            from nba.nba_four_market_shadow import historical
            hist,players,_=historical(Path(a.model)/"docs/nba_v5_archive/first",Path(a.model)/"docs/nba_v5_grades/first")
            results=[];prior=[];indexes={}
            for gid in ["401910235","401910236","401910237","401910238","401910239","401910240"]:
                p,h=r5.read_parent(Path(a.original),gid)
                if not p:raise ValueError("Jan 1 parent unavailable")
                cut=p["training_cutoff_date"]
                if cut not in indexes:indexes[cut]=r5.baselines(hist,cut)
                v=r5.build(p,indexes[cut],t,h,posthoc=True);prior.append(v)
                r=rank6_from_rank5(v,sha(canonical(v)),t,posthoc=True);results.append(r);exclusive(out/"receipts"/(gid+".json"),r)
            assert sum(p["eligible_parent_rows"] for p in prior)==241
            details=audit(prior,hist,players);(out/"baseline_audit.json").write_bytes(canonical(details)+b"\n");print("RANK6_BASELINE_AUDIT",json.dumps(details,sort_keys=True))
            z=[x for r in results for x in r["unpriced_selection"]];p5=[x for p in prior for x in p["empirical_selection"]]
            print("RANK6_POSTHOC",json.dumps(dict(n=len(z),market=dict(collections.Counter(q["market"] for q in z)),side=dict(collections.Counter(q["side"] for q in z)),p_cond=safe_mean([q["p_hit_if_play"] for q in z]),rank5_bands=dict(collections.Counter(band(q["p_hit_if_play"]) for q in p5)),rank6_bands=dict(collections.Counter(band(q["p_hit_if_play"]) for q in z)),market_status="BLOCKED_NO_AUTHORIZED_QUOTES",posthoc_only=True),sort_keys=True))
            s["status"]="POSTHOC_ONLY"
        elif t.astimezone(ET).date()<dt.date.fromisoformat(POLICY["start_et"]):s["status"]="REGISTERED_NOT_STARTED"
        else:
            events,schedule_hash=live_schedule(t);s.update(scheduled_games=len(events),schedule_sha256=schedule_hash)
            ledger=Path(a.ledger)
            for gid,e in events.items():
                if (ledger/"receipts"/(gid+".json")).exists():
                    p,h=r5.read_parent(ledger,gid)
                    if not p or p["rank_parameters_sha256"]!=HASH or p["tipoff_utc"]!=e["tipoff_utc"]:s["states"][gid]="BLOCKED_EXISTING_CONFLICT";continue
                    s["existing"].append(gid);s["states"][gid]="ALREADY_CAPTURED";continue
                if e["state"]!="pre" or e["postponed"] or utc(e["tipoff_utc"])<=t:s["states"][gid]="NOT_PREGAME";continue
                p,h=r5.read_parent(Path(a.parent),gid)
                if not p:s["states"][gid]="AWAITING_RANK5_PARENT";continue
                if p["tipoff_utc"]!=e["tipoff_utc"]:s["states"][gid]="SCHEDULE_CONFLICT";continue
                decision=now()
                if utc(e["tipoff_utc"])-decision<dt.timedelta(minutes=2) or decision-utc(p["source_forecast_at_utc"])>dt.timedelta(minutes=30):
                    s["states"][gid]="STALE_OR_LATE_PARENT";continue
                report,rh=read_resolved_report(Path(a.injury),gid,decision)
                if report is None:s["states"][gid]="BLOCKED_NO_FRESH_OFFICIAL_REPORT";continue
                r=rank6_from_rank5(p,h,decision,report,rh,e["teams"])
                exclusive(out/"receipts"/(gid+".json"),r);s["emitted"].append(gid);s["states"][gid]="UNPRICED_DIAGNOSTIC_EMITTED"
            if s["emitted"]:s["status"]="UNPRICED_DIAGNOSTIC_EMITTED"
            elif not events:s["status"]="OFF_SLATE"
            elif len(s["existing"])==len(events):s["status"]="ACTIVE_ALREADY_CAPTURED"
            elif all(e["postponed"] for e in events.values()):s["status"]="SLATE_POSTPONED"
            s["coverage_complete"]=len(s["emitted"])+len(s["existing"])==len(events)
    except Exception as ex:s["status"]="BLOCKED_SOURCE_OR_VALIDATION";s["error"]=type(ex).__name__+": "+str(ex)[:400]
    (out/"manifest.json").write_bytes(canonical(s)+b"\n");print("RANK6_STATUS",json.dumps(s,sort_keys=True))
    return 0 if s["status"] in ("POSTHOC_ONLY","REGISTERED_NOT_STARTED","OFF_SLATE","SLATE_POSTPONED","ACTIVE_ALREADY_CAPTURED","UNPRICED_DIAGNOSTIC_EMITTED") else 2
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for k in ("model","original","parent","injury","ledger","out"):p.add_argument("--"+k,required=True)
    p.add_argument("--replay",action="store_true");raise SystemExit(run(p.parse_args()))
