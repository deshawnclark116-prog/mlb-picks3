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
        x={"pid":str(r["player_id"]),"market":m,"key":(str(r["player_id"]),m),"name":r.get("player") or "","active":p_active,"confirmed":r.get("starter_evidence")=="CONFIRMED_STARTER","a":a,"cond":cond,"uncond":uncond,"raw":raw,"fallback":fallback,"played":played,"graded":graded,"hit":hit,"target":target,"minutes":r.get("minutes_mean"),"actual_minutes":actual.get("minutes_actual") if actual else None,"native_mean":mean,"mean_basis":r.get("mean_basis","UNSPECIFIED"),"model_version":r.get("model_version"),"day":tip.astimezone(__import__("zoneinfo").ZoneInfo("America/New_York")).date().isoformat()}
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
        card={name:sorted(rows,key=lambda x:(-x[k],x["name"].casefold(),x["market"]))[:4] for name,k in (("A","a"),("Bcond","cond"),("Buncond","uncond"))}
        card["Bcond75"]=sorted((x for x in rows if x["active"]>=.75),key=lambda x:(-x["cond"],x["name"].casefold(),x["market"]))[:4]
        cardsets[label].append(card)
    if legacy_game:
        old_keys={(x["player_id"],x["market"]):x for x in legacy if x["market"] in markets}
        for x in eligible:
            if x["key"] in old_keys:
                p=old_keys[x["key"]]["p"]
                bands[int(p*10)].append({**x,"legacy":p})
summary={"scope":"V5-only frozen archives (not deployed specialist); no retraining, odds or source mutation","counts":dict(counts),"fallback_overlap":dict(overlap),"contract_diagnostics":dict(discrepancy),"cards":{k:report_game_cards(v) for k,v in cardsets.items()},"full_pool":{k:{"rows":len(v),"A_unconditional":metrics(v,"a",False),"A_conditional":metrics(v,"a",True),"Bcond":metrics(v,"cond",True),"Buncond":metrics(v,"uncond",False),"dnp":sum(x["graded"] and not x["played"] for x in v),"ungraded":sum(not x["graded"] for x in v)} for k,v in pools.items()},"legacy_bands":{str(k):{"n":len(v),"p_active":round(sum(x["active"] for x in v)/len(v),6),"dnp":sum(x["graded"] and not x["played"] for x in v),"stored_unconditional":metrics(v,"legacy",False),"pure_conditional":metrics(v,"cond",True),"pure_unconditional":metrics(v,"uncond",False)} for k,v in sorted(bands.items())},"examples":examples}
def characterize(rows):
    minute=[r["minutes"] for r in rows if isinstance(r.get("minutes"),(int,float))]
    actual_min=[r["actual_minutes"] for r in rows if r["played"] and isinstance(r.get("actual_minutes"),(int,float))]
    return {"n":len(rows),"market":dict(C.Counter(r["market"] for r in rows)),
            "thresholds":dict(C.Counter(r["market"]+"|"+str(r["target"]) for r in rows)),
            "mean_pactive":round(sum(r["active"] for r in rows)/len(rows),5) if rows else None,
            "pactive_lt75":sum(r["active"]<.75 for r in rows),"dnp":sum(r["graded"] and not r["played"] for r in rows),
            "minutes_nonmissing":len(minute),"mean_frozen_forecast_minutes":round(sum(minute)/len(minute),4) if minute else None,
            "mean_actual_minutes_if_playing":round(sum(actual_min)/len(actual_min),4) if actual_min else None,
            "minutes_bands":dict(C.Counter("missing" if not isinstance(r.get("minutes"),(int,float)) else "<12" if r["minutes"]<12 else "12-<20" if r["minutes"]<20 else "20-<28" if r["minutes"]<28 else "28+" for r in rows)),
            "conditional":metrics(rows,"cond",True),"unconditional":metrics(rows,"uncond",False)}
cards=cardsets["all_pretip_v5"]
d={}
for a,b in (("A","Bcond"),("Buncond","Bcond"),("A","Bcond75"),("Bcond","Bcond75")):
    left=[];right=[];same=[]
    for game in cards:
        x={r["key"]:r for r in game[a]};y={r["key"]:r for r in game[b]}
        left.extend(x[k] for k in x.keys()-y.keys());right.extend(y[k] for k in y.keys()-x.keys());same.extend(x[k] for k in x.keys()&y.keys())
    d[a+"__"+b]={"left_only":characterize(left),"right_only":characterize(right),"common":characterize(same)}
floor_rows=[r for g in cards for r in g["Bcond75"]]
result={"scope":"same frozen V5-only 314-game cohort; >=75% diagnostic floor predefined, not tuned","changed_cards":d,"Bcond75_full":characterize(floor_rows),"Bcond75_short_cards":sum(len(g["Bcond75"])<4 for g in cards),"Bcond75_same_player_cards":sum(len({r["pid"] for r in g["Bcond75"]})<len(g["Bcond75"]) for g in cards)}
def threshold_provenance(rows):
    known=[r for r in rows if r["mean_basis"]=="CONDITIONAL_ON_PLAYING"]
    return {"n":len(rows),"mean_basis":dict(C.Counter(r["mean_basis"] for r in rows)),
        "conditional_mean_known":len(known),
        "avg_conditional_mean_minus_threshold":round(sum(r["native_mean"]-r["target"] for r in known)/len(known),6) if known else None,
        "threshold_below_rounded_cond_mean":sum(r["target"]<whole(r["native_mean"]) for r in known),
        "threshold_above_counterfactual_uncond_rounded":sum(r["target"]>whole(r["native_mean"]*r["active"]) for r in known),
        "pactive_bands":dict(C.Counter("<75" if r["active"]<.75 else "75-<90" if r["active"]<.90 else "90-<95" if r["active"]<.95 else "95+" for r in rows)),
        "one_plus_3pm":sum(r["market"]=="three_pointers_made" and r["target"]==1 for r in rows),
        "by_market":{m:{"n":len(rs),"mean_cond_minus_threshold":round(sum(r["native_mean"]-r["target"] for r in rs)/len(rs),6) if rs else None} for m in sorted(markets) for rs in [[r for r in known if r["market"]==m]]}}
def cluster_interval(games,a,b,reps=6000):
    totals=C.defaultdict(lambda:[0,0,0,0,0,0])
    for game in games:
        first=game[a][0] if game[a] else game[b][0]
        z=totals[first["day"]]
        for i,k in enumerate((a,b)):
            rows=[r for r in game[k] if r["graded"]]
            z[i*3]+=sum(r["hit"] for r in rows)
            z[i*3+1]+=len(rows)
            z[i*3+2]+=sum(r["played"] for r in rows)
    days=sorted(totals)
    def delta(keys):
        t=[sum(totals[k][i] for k in keys) for i in range(6)]
        return t[3]/t[4]-t[0]/t[1],t[3]/t[5]-t[0]/t[2]
    rng=random.Random(5817)
    samples=[delta(rng.choices(days,k=len(days))) for _ in range(reps)]
    center=delta(days);interval=[]
    for i in range(2):
        v=sorted(x[i] for x in samples);interval.append([round(v[int(.025*reps)],6),round(v[int(.975*reps)-1],6)])
    return {"dates":len(days),"reps":reps,"unconditional_delta":center[0],"played_only_delta":center[1],"unconditional_ci95":interval[0],"played_only_ci95":interval[1]}
thresholds={"full_pool":threshold_provenance(pools["all_pretip_v5"]),"comparisons":{}}
for a,b in (("A","Bcond75"),("Buncond","Bcond75")):
    left=[];right=[]
    for game in cards:
        x={r["key"]:r for r in game[a]};y={r["key"]:r for r in game[b]}
        left.extend(x[k] for k in x.keys()-y.keys());right.extend(y[k] for k in y.keys()-x.keys())
    thresholds[a+"__"+b]={"left_only":threshold_provenance(left),"right_only":threshold_provenance(right),"left_characteristics":characterize(left),"right_characteristics":characterize(right),"paired_date_bootstrap":cluster_interval(cards,a,b)}
print("NBA_THRESHOLD_PROVENANCE "+json.dumps(thresholds,separators=(",",":")),flush=True)
print("NBA_CONTRACT_MOVED "+json.dumps(result,separators=(",",":")),flush=True)
print("NBA_CONTRACT "+json.dumps(summary,separators=(",",":")),flush=True)
