"""Read-only three-producer live rehearsal. Run only for genuinely upcoming games.
No serving files, archive rewrites, odds, or model changes. All artifacts stay in a fresh run directory.
"""
from __future__ import annotations
import argparse,datetime as dt,hashlib,json,math,subprocess,sys
from pathlib import Path
from nba.nba_shared_availability import validate_parent,utc,GAP,digest
MODELS=("V3","V4","V5")
STATS={"points":"pts","rebounds":"reb","assists":"ast","three_pointers_made":"tpm"}
OWNER={"points":"V5","rebounds":"V3","assists":"V4","three_pointers_made":"V3"}
FLOOR={"points":6,"rebounds":3,"assists":2,"three_pointers_made":1}
def now():return dt.datetime.now(dt.timezone.utc)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_text())
def write_new(p,x):
    with p.open("x") as f:json.dump(x,f,sort_keys=True,indent=2,allow_nan=False)
def whole(x):
    k=math.floor(x);return k+int(x-k>=.6-1e-10)
def probability(row,m,t):
    c=row["cdf_lattice"]["cdf"];p=row["p_active"]
    if not 1<=t<=len(c) or p<=0:return None
    v=(1-c[t-1])/p if m=="V3" else 1-c[t-1]
    if not -1e-6<=v<=1+1e-6:return None
    return min(1,max(0,v))
def external(history,pid,market,before,gid):
    prior=[]
    for g in history:
        if str(g["game_id"])==gid or str(g.get("season_type"))!="2" or utc(g["date"])>before:continue
        p=next((p for p in g["players"] if str(p["id"])==pid and p["min"]>0),None)
        if p is None:continue
        prior.append((g,p))
        if len(prior)==10:break
    if len(prior)!=10:return None
    avg=sum(p[STATS[market]] for _,p in prior)/10
    return {"target":math.floor(avg)+1,"line":math.floor(avg)+.5,"trailing10_average":avg,
            "trailing10_minutes":sum(p["min"] for _,p in prior)/10,
            "prior_game_ids":[str(g["game_id"]) for g,_ in prior],"latest_prior_date":prior[0][0]["date"]}
def make_game_receipt(envelope,docs,times,history,gid,certified_at,source_hashes):
    payload=envelope["payload"];freeze=utc(payload["frozen_at_utc"]);games={}
    if set(docs)!=set(MODELS) or set(times)!=set(MODELS):raise ValueError("NBA_LIVE_MISSING_PRODUCER")
    for m in MODELS:
        t=times[m];started,completed=utc(t["started"]),utc(t["completed"])
        if not started<=completed<=certified_at:raise ValueError("NBA_LIVE_INVALID_RUNTIME_CLOCK")
        validate_parent(envelope,docs[m],completed)
        found=[g for g in docs[m]["games"] if str(g["game_id"])==gid]
        if len(found)!=1 or not found[0].get("rows"):raise ValueError("NBA_LIVE_GAME_MISSING_PRODUCER")
        g=found[0];tip=utc(g["tipoff_utc"]);at=utc(g["forecast_at_utc"])
        if not started<=at<=completed or not freeze<=at or completed>tip-GAP or certified_at>tip-GAP:
            raise ValueError("NBA_LIVE_STRICT_PRETIP_COMPLETION_FAILED")
        games[m]=g
    if len({(g["home_id"],g["away_id"],g["tipoff_utc"]) for g in games.values()})!=1:
        raise ValueError("NBA_LIVE_GAME_IDENTITY_MISMATCH")
    before=min(utc(g["forecast_at_utc"]) for g in games.values())-dt.timedelta(hours=12)
    source_rows={};expanded=[];excluded=[]
    for m,g in games.items():
        keys=set()
        for r in g["rows"]:
            market=r["market"];key=(str(r["team_id"]),str(r["player_id"]),market)
            if str(r["game_id"])!=gid or key in keys:raise ValueError("NBA_LIVE_ROW_IDENTITY")
            keys.add(key)
            # Validate native Points diagnostic for every emitted, active Points row.
            if market=="points" and r["reported_status"]!="OUT" and r["p_active"]>0:
                d=r.get("points_evaluation") or {}
                if d.get("schema")!="NBA_POINTS_CONDITIONAL_EVAL_V1" or d.get("conditioning")!="PLAYED" or len(d.get("cdf_0_to_59",[]))!=60:
                    raise ValueError("NBA_LIVE_POINTS_EVAL_MISSING")
                if (m=="V4" and d.get("kind") not in ("POISSON","NEGATIVE_BINOMIAL")) or (m!="V4" and d.get("kind")!="EMPIRICAL_PLAYED_DRAWS"):
                    raise ValueError("NBA_LIVE_POINTS_WRONG_NATIVE_DISTRIBUTION")
            source_rows.setdefault(key,{})[m]=r
            if OWNER.get(market)!=m:continue
            if r["reported_status"]=="OUT" or r["p_active"]<=0:
                excluded.append({"key":key,"model":m,"reason":"OUT_OR_ZERO_PARTICIPATION"});continue
            mu=r["mean"]/r["p_active"] if m=="V3" else r["mean"]
            e1=whole(r["mean"])
            if e1<FLOOR[market]:
                excluded.append({"key":key,"model":m,"reason":"NATIVE_FLOOR"});continue
            ext=external(history,key[1],market,before,gid)
            targets={"E1":e1,"E2":whole(mu),"E2half":math.floor(mu)+1,"E3":ext["target"] if ext else None}
            probs={c:probability(r,m,t) if t is not None else None for c,t in targets.items()}
            mn=r.get("eval_conditional_minutes_mean")
            md=mn-ext["trailing10_minutes"] if ext and mn is not None else None
            rec={"key":key,"model":m,"player":r["player"],"p_plays":r["p_active"],"mu_cond":mu,"mu_uncond":r["mean"] if m=="V3" else mu*r["p_active"],
                 "targets":targets,"probabilities":probs,"threshold_source":"MODEL_NATIVE_OR_PINNED_HISTORICAL_NOT_BOOK_LINE",
                 "e2_half_line":math.floor(mu)+.5,"external":ext,"eval_conditional_minutes_mean":mn,"minute_delta":md,
                 "minutes_group":"unknown" if md is None else "increase_ge4" if md>=4 else "decrease_ge4" if md<=-4 else "steady_abs_lt4"}
            rec["paired_eligible"]=r["p_active"]>=.75 and all(v is not None for v in probs.values())
            expanded.append(rec)
    common=[r for r in expanded if r["paired_eligible"]]
    cards={c:sorted(common,key=lambda r:(-r["probabilities"][c],r["key"]))[:4] for c in ("E1","E2","E2half","E3")}
    coverage={"points_union":sum(k[2]=="points" for k in source_rows),
              "points_all3":sum(k[2]=="points" and len(v)==3 for k,v in source_rows.items()),
              "points_all3_75":sum(k[2]=="points" and len(v)==3 and all(r["reported_status"]!="OUT" and r["p_active"]>=.75 for r in v.values()) for k,v in source_rows.items())}
    return {"schema":"NBA_LIVE_SHARED_E_CELLS_RESEARCH_V1","game_id":gid,"tipoff_utc":games["V3"]["tipoff_utc"],
            "certified_at_utc":certified_at.isoformat(),"shared_availability_sha256":envelope["sha256"],"frozen_at_utc":freeze.isoformat(),
            "runtime":times,"source_hashes":source_hashes,"model_input_same_availability":True,"same_p_plays_estimator":False,
            "odds_used":False,"promoted":False,"rows":expanded,"excluded":excluded,"cards":cards,"coverage":coverage,
            "policy":{"p_plays_floor":.75,"half_benchmark":"floor(mu_cond)+0.5","historical_target":"last ten played, twelve-hour lag before earliest forecast","native_round_up_at":.6}}
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--out",required=True,type=Path);ap.add_argument("--window-hours",type=float,default=4)
    ap.add_argument("--history",required=True,type=Path);ap.add_argument("--prior-history",required=True,type=Path)
    ap.add_argument("--pbp",required=True,type=Path);ap.add_argument("--prior-pbp",required=True,type=Path)
    ap.add_argument("--history-cache",required=True,type=Path);ap.add_argument("--grades",required=True,type=Path);ap.add_argument("--features",required=True,type=Path)
    ap.add_argument("--calibration",type=Path)
    a=ap.parse_args();out=a.out.resolve();out.mkdir(parents=True,exist_ok=False)
    archive=out/"empty_archive";archive.mkdir()
    stages={}
    def run(label,module,*args):
        start=now();result=subprocess.run([sys.executable,"-u","-m",module,*map(str,args)],check=False)
        end=now();stages[label]={"started":start.isoformat(),"completed":end.isoformat(),"exit_code":result.returncode}
        write_new(out/(label+"_runtime.json"),stages[label])
        if result.returncode:raise RuntimeError("NBA_LIVE_STAGE_FAILED:"+label)
    fixture=out/"fixtures.json";espn=out/"espn.json";official=out/"official.json";shared=out/"shared_availability.json"
    paths={m:out/(m+".json") for m in MODELS}
    run("fixtures","nba.nba_rolling_future_fixtures","--days",2,"--out",fixture)
    run("espn","nba.nba_live_injury_source","--out",espn)
    run("official","nba.nba_v5_official_injuries","--out",official)
    run("V3","nba.nba_v3_shadow_publish","--fixture",fixture,"--injury-snapshot",espn,"--shared-official-snapshot",official,"--shared-availability-out",shared,"--shared-complete-history","--archive-root",archive,"--history-cache",a.history_cache,"--window-hours",a.window_hours,"--draws",8000,"--out",paths["V3"])
    if not shared.exists() or not paths["V3"].exists():
        write_new(out/"status.json",{"status":"NO_ELIGIBLE_PRETIP_GAMES","certified_games":0});return
    run("V4","nba.nba_v4_forecast","--history",a.prior_history,"--history",a.history,"--v3",paths["V3"],"--shared-availability",shared,"--out",paths["V4"])
    extra=["--calibration",a.calibration] if a.calibration and a.calibration.exists() else []
    run("V5","nba.nba_v5_forecast","--games",a.prior_history,"--games",a.history,"--pbp",a.prior_pbp,"--pbp",a.pbp,"--v3",paths["V3"],"--shared-availability",shared,"--sims",10000,"--grades",a.grades,"--features",a.features,"--out",paths["V5"],*extra)
    envelope=read(shared);docs={m:read(p) for m,p in paths.items()}
    v3_history=docs["V3"].get("research_history_source_audit") or {}
    if v3_history.get("collector")!="COMPLETE_EASTERN_V1":raise ValueError("NBA_LIVE_MISSING_REPAIRED_HISTORY_AUDIT")
    # Check raw source payloads against canonical evidence hashes; not just matching strings in outputs.
    for fname,k in [(espn,"espn_payload_sha256"),(official,"official_payload_sha256")]:
        if digest(read(fname))!=envelope["payload"][k]:raise ValueError("NBA_LIVE_RAW_SOURCE_HASH_MISMATCH")
    history=sorted((json.loads(x) for x in a.history.read_text().splitlines() if x),key=lambda g:utc(g["date"]),reverse=True)
    v5_dates=[utc(g["date"]).date().isoformat() for g in history]
    history_receipt=out/"history_source_comparison.json"
    write_new(history_receipt,{"schema":"NBA_LIVE_HISTORY_SOURCE_COMPARISON_V1","v3":v3_history,"v5_current_input":{"min_game_date_utc":min(v5_dates,default=None),"max_game_date_utc":max(v5_dates,default=None),"distinct_game_dates":len(set(v5_dates)),"games":len(history),"played_box_rows":sum(len(g["players"]) for g in history)},"v5_current_input_sha256":sha(a.history)})
    source_hashes={"history_source_comparison":sha(history_receipt),**{m:sha(p) for m,p in paths.items()},"espn":sha(espn),"official":sha(official),"fixture":sha(fixture),"availability":sha(shared),"current_history":sha(a.history),"prior_history":sha(a.prior_history),"current_pbp":sha(a.pbp),"prior_pbp":sha(a.prior_pbp),"features":sha(a.features),"grades":sha(a.grades)}
    result={"status":"RESEARCH_ONLY","certified_games":[],"rejected":{}}
    for gid in envelope["payload"]["games"]:
        try:
            receipt=make_game_receipt(envelope,docs,{m:stages[m] for m in MODELS},history,str(gid),now(),source_hashes)
            # Check actual end of receipt generation rather than model's forecast clock.
            if now()>utc(receipt["tipoff_utc"])-GAP:raise ValueError("NBA_LIVE_RECEIPT_AFTER_CUTOFF")
            path=out/("receipt_"+gid+".json")
            write_new(path,receipt)
            written=now()
            if written>utc(receipt["tipoff_utc"])-GAP:
                raise ValueError("NBA_LIVE_RECEIPT_WRITE_OVER_CUTOFF_UNCERTIFIED")
            # A receipt without this post-write acknowledgement is NOT certified.
            write_new(out/("certification_"+gid+".json"),{"receipt_sha256":sha(path),"observed_receipt_written_at_utc":written.isoformat(),"strict_cutoff_utc":(utc(receipt["tipoff_utc"])-GAP).isoformat()})
            result["certified_games"].append(gid)
        except (ValueError,KeyError,TypeError) as e:result["rejected"][gid]=str(e)
    write_new(out/"status.json",result);print("NBA_SHARED_LIVE_STATUS",json.dumps(result),flush=True)
if __name__=="__main__":main()
