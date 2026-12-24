"""Frozen V5-only diagnostic; never a deployed specialist receipt or model fit."""
import collections as C, json, math, random
from pathlib import Path
from datetime import datetime
from nba.nba_v5_exact_card_audit import load_archive, select, whole, MINIMUM
markets={"points","rebounds","assists","three_pointers_made"}
grade_dir=Path("docs/nba_v5_grades/last")
archive=Path("docs/nba_v5_archive/last")
grades={p.stem:json.loads(p.read_text()) for p in grade_dir.glob("*.json")}
def valid(p): return isinstance(p,(float,int)) and math.isfinite(p) and 0<=p<=1
def dt(s):return datetime.fromisoformat(s.replace("Z","+00:00"))
def metrics(rows, pkey, conditional):
    r=[x for x in rows if x["graded"] and (not conditional or x["played"])]
    if not r:return {"n":0}
    n=len(r); y=sum(x["hit"] for x in r)
    eps=1e-12
    return {"n":n,"hits":y,"hit_rate":round(y/n,6),"p":round(sum(x[pkey] for x in r)/n,6),"brier":round(sum((x[pkey]-x["hit"])**2 for x in r)/n,6),"logloss":round(-sum(math.log(max(eps,x[pkey] if x["hit"] else 1-x[pkey])) for x in r)/n,6)}
def report_game_cards(cards):
    result={}
    for name in ("A","Bcond","Buncond"):
        selected=[x for g in cards for x in g[name]]
        k={"A":"a","Bcond":"cond","Buncond":"uncond"}[name]
        result[name]={"selected":len(selected),"cards":len(cards),"short_cards":sum(len(g[name])<4 for g in cards),"ungraded_selected":sum(not x["graded"] for x in selected),"dnp_selected":sum(x["graded"] and not x["played"] for x in selected),"fallback_selected":sum(x["fallback"] for x in selected),"same_player_cards":sum(len({x["pid"] for x in g[name]})<len(g[name]) for g in cards),"market_counts":dict(C.Counter(x["market"] for x in selected)),"A_probability_on_dnp_as_loss":metrics(selected,k,False),"A_probability_on_played":metrics(selected,k,True),"clean_unconditional":metrics(selected,"uncond",False),"clean_conditional":metrics(selected,"cond",True),"per_market":{m:{"unconditional":metrics([x for x in selected if x["market"]==m],"uncond",False),"conditional":metrics([x for x in selected if x["market"]==m],"cond",True)} for m in sorted(markets)}}
        if name!="A":
            # Compare separate top-card policies on matched game visits, not on different games.
            diff=[]; moved=0
            for g in cards:
                a,b=g["A"],g[name]
                moved+=len(set(x["key"] for x in b)-set(x["key"] for x in a))
                if len(a)==len(b)==4 and all(x["graded"] for x in a+b):
                    diff.append((sum(x["hit"] for x in b)-sum(x["hit"] for x in a))/4)
            rng=random.Random(4329)
            boot=sorted(sum(rng.choice(diff) for _ in diff)/len(diff) for _ in range(800)) if diff else []
            result[name]["slots_changed_vs_A"]=moved
            result[name]["paired_game_hit_delta"]=round(sum(diff)/len(diff),6) if diff else None
            result[name]["paired_game_hit_delta_ci"]=[round(boot[20],6),round(boot[779],6)] if boot else None
    return result
counts=C.Counter(); overlap=C.Counter(); discrepancy=C.Counter(); examples=[]; bands=C.defaultdict(list); pools=C.defaultdict(list); cardsets=C.defaultdict(list)
for path in sorted(list(archive.glob("*.json"))+list(archive.glob("*.json.gz"))):
  for game in load_archive(path).get("games",[]):
    gid=str(game["game_id"])
    if gid not in grades: counts["missing_grade_game"]+=1;continue
    t,tip=dt(game["forecast_at_utc"]),dt(game["tipoff_utc"])
    if t>=tip:counts["posttip"]+=1;continue
    counts["graded_pretip"]+=1
    if (tip-t).total_seconds()<900:counts["later_than_specialist_T15"]+=1
    grade=grades[gid]["rows"]; matched={(str(r["player_id"]),r["market"]):r for r in grade}
    legacy=select(game,grade,require_confirmed=True)
    legacy_game=bool(legacy)
    if legacy_game:
        counts["legacy_games"]+=1
        for r in game["rows"]:
            if r.get("starter_evidence")=="CONFIRMED_STARTER" and r.get("reach_probabilities") is None:
                overlap["legacy_confirmed_missing_any_market_raw"]+=1
                if r.get("market") in markets:overlap["legacy_confirmed_missing_four_markets_raw"]+=1
    eligible=[]
    for r in game["rows"]:
        m=r.get("market")
        if m not in markets or r.get("reported_status")=="OUT":continue
        mean=r.get("mean")
        if not isinstance(mean,(int,float)) or not math.isfinite(mean) or mean<0:continue
        target=whole(mean)
        if target<MINIMUM[m]:continue
        lat=r.get("cdf_lattice") or {};cdf=lat.get("cdf") or []
        p_active=r.get("p_active")
        if lat.get("step")!=1 or not cdf or not valid(p_active):counts["invalid_contract"]+=1;continue
        raw=1-cdf[target-1] if target<=len(cdf) else 0
        if not valid(raw):counts["invalid_contract"]+=1;continue
        saved=r.get("reach_probabilities") or {}
        match=saved.get("whole_projection")==target
        inclusive=saved.get("probability_including_dnp")
        conditional=saved.get("probability_if_playing")
        # B conditional uses existing calibrated conditional reach when available;
        # otherwise no conversion beyond the frozen conditional CDF.
        cond=float(conditional) if match and valid(conditional) else raw
        a=float(inclusive) if match and valid(inclusive) else raw
        fallback=not(match and valid(inclusive))
        uncond=p_active*cond
        discrepancy["matched_reach"]+=not fallback
        discrepancy["missing_reach"]+=r.get("reach_probabilities") is None
        discrepancy["fallback"]+=fallback
        discrepancy["calibrated_cond_vs_cdf_gt_1e-6"]+=abs(cond-raw)>1e-6
        if not fallback:
            discrepancy["stored_inclusive_vs_product_gt_1e-6"]+=abs(a-uncond)>1e-6
            discrepancy["stored_inclusive_vs_product_gt_1pp"]+=abs(a-uncond)>.01
            discrepancy["stored_inclusive_gt_pactive"]+=a>p_active+1e-6
        if legacy_game and r.get("starter_evidence")=="CONFIRMED_STARTER":
            overlap["confirmed_four_market_eligible"]+=1
            overlap["confirmed_four_market_eligible_fallback"]+=fallback
            overlap["confirmed_four_market_eligible_missing_and_fallback"]+=fallback and r.get("reach_probabilities") is None
            if p_active>=.75:
                overlap["confirmed_pactive75_eligible_fallback"]+=fallback
                overlap["confirmed_pactive75_missing_and_fallback"]+=fallback and r.get("reach_probabilities") is None
        actual=matched.get((str(r["player_id"]),m))
        played=bool(actual and actual.get("played"))
        graded=actual is not None and (not played or actual.get("actual") is not None)
        hit=int(played and actual.get("actual") is not None and actual["actual"]>=target) if actual else 0
        x={"pid":str(r["player_id"]),"market":m,"key":(str(r["player_id"]),m),"name":r.get("player") or "","active":p_active,"confirmed":r.get("starter_evidence")=="CONFIRMED_STARTER","a":a,"cond":cond,"uncond":uncond,"raw":raw,"fallback":fallback,"played":played,"graded":graded,"hit":hit,"target":target}
        eligible.append(x)
        if fallback and len(examples)<15:examples.append({**x,"gid":gid})
    # Keep same legacy 181 game cohort AND all source-eligible pre-tip games separately.
    # A uses specialist UI ordering (name/market ties; Python lexical approximates JS localeCompare).
    groups={"all_pretip_v5":eligible}
    if legacy_game:groups["legacy181_confirmed_active"]=[x for x in eligible if x["confirmed"] and x["active"]>=.75]
    if (tip-t).total_seconds()>=900:groups["specialistT15_source_eligible_v5"]=eligible
    for label,rows in groups.items():
        if not rows:continue
        pools[label].extend(rows)
        cardsets[label].append({name:sorted(rows,key=lambda x:(-x[k],x["name"].casefold(),x["market"]))[:4] for name,k in (("A","a"),("Bcond","cond"),("Buncond","uncond"))})
    if legacy_game:
        old_keys={(x["player_id"],x["market"]):x for x in legacy if x["market"] in markets}
        for x in eligible:
            if x["key"] in old_keys:
                p=old_keys[x["key"]]["p"]
                bands[int(p*10)].append({**x,"legacy":p})
summary={"scope":"V5-only frozen archives (not deployed specialist); no retraining, odds or source mutation","counts":dict(counts),"fallback_overlap":dict(overlap),"contract_diagnostics":dict(discrepancy),"cards":{k:report_game_cards(v) for k,v in cardsets.items()},"full_pool":{k:{"rows":len(v),"A_unconditional":metrics(v,"a",False),"A_conditional":metrics(v,"a",True),"Bcond":metrics(v,"cond",True),"Buncond":metrics(v,"uncond",False),"dnp":sum(x["graded"] and not x["played"] for x in v),"ungraded":sum(not x["graded"] for x in v)} for k,v in pools.items()},"legacy_bands":{str(k):{"n":len(v),"p_active":round(sum(x["active"] for x in v)/len(v),6),"dnp":sum(x["graded"] and not x["played"] for x in v),"stored_unconditional":metrics(v,"legacy",False),"pure_conditional":metrics(v,"cond",True),"pure_unconditional":metrics(v,"uncond",False)} for k,v in sorted(bands.items())},"examples":examples}
print("NBA_CONTRACT "+json.dumps(summary,separators=(",",":")),flush=True)
