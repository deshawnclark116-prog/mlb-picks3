"""Read-only historical V5 audit: not a replay of the live specialist board."""
import json, collections, math, sys
from pathlib import Path
from datetime import datetime
from nba.nba_v5_exact_card_audit import load_archive,select,paired_metrics,MINIMUM,whole,reach
ROOT=Path("docs"); markets={"points","rebounds","assists","three_pointers_made"}
grades={p.stem:json.loads(p.read_text()) for p in (ROOT/"nba_v5_grades/last").glob("*.json")}
ar=ROOT/"nba_v5_archive/last"
count=collections.Counter();excluded=collections.Counter();threshold=collections.defaultdict(collections.Counter)
by_rank=collections.defaultdict(list); new_rank=collections.defaultdict(list);cards=[];misslabels=collections.Counter();misscount=collections.Counter();repeat=collections.Counter();same_player=collections.Counter();filtered=[];all_pool=[];no_lineup=[];missing=[];prob_contract=collections.Counter();cohorts=collections.defaultdict(list)
for p in sorted(list(ar.glob("*.json"))+list(ar.glob("*.json.gz"))):
 for g in load_archive(p).get("games",[]):
  gid=str(g["game_id"]);grade=grades.get(gid)
  if grade is None:count["missing_grade"]+=1;missing.append(gid);continue
  if not g.get("forecast_at_utc") or datetime.fromisoformat(g["forecast_at_utc"].replace("Z","+00:00"))>=datetime.fromisoformat(g["tipoff_utc"].replace("Z","+00:00")):count["non_pretip"]+=1;continue
  count["graded_pretip"]+=1;rows=g.get("rows",[])
  stage=[r for r in rows if r.get("market") in MINIMUM]
  stages={"market_rows":len(stage),"raw_confirmed_players":len({str(r.get("player_id")) for r in stage if r.get("starter_evidence")=="CONFIRMED_STARTER"})}
  stage=[r for r in stage if r.get("reported_status")!="OUT" and float(r.get("p_active") or 0)>=.75]
  stages["active_rows"]=len(stage)
  stage=[r for r in stage if r.get("starter_evidence")=="CONFIRMED_STARTER"]
  stages["confirmed_active_rows"]=len(stage)
  stage=[r for r in stage if isinstance(r.get("mean"),(int,float)) and math.isfinite(r["mean"]) and r["mean"]>=0 and whole(r["mean"])>=MINIMUM[r["market"]]]
  stages["above_floor_rows"]=len(stage)
  stage=[r for r in stage if reach(r,whole(r["mean"])) is not None]
  stages["cdf_rows"]=len(stage)
  elig=select(g,grade["rows"],require_confirmed=True)
  if not elig:
   reason=next((k for k in ("market_rows","active_rows","confirmed_active_rows","above_floor_rows","cdf_rows") if stages[k]==0),"probability_contract_or_value")
   excluded[reason]+=1;no_lineup.append({"game":gid,"tip":g["tipoff_utc"],"forecast":g["forecast_at_utc"],"reason":reason,"confirmed_players":stages["raw_confirmed_players"],"lead_min":(datetime.fromisoformat(g["tipoff_utc"].replace("Z","+00:00"))-datetime.fromisoformat(g["forecast_at_utc"].replace("Z","+00:00"))).total_seconds()/60});continue
  count["with_eligible"]+=1
  # Only the four published markets. This is V5-only sensitivity, NOT specialist board.
  pool=[r for r in elig if r["market"] in markets]
  all_pool.extend(pool);filtered.extend(pool[:4])
  for rank,r in enumerate(pool,1):new_rank["1-4" if rank<=4 else "5-10" if rank<=10 else "11+"].append(r);cohorts[r["market"]].append(r)
  for rank,r in enumerate(elig,1):
   by_rank["1-4" if rank<=4 else "5-10" if rank<=10 else "11+"].append(r)
   if rank<=4:
    threshold[r["market"]][str(r["target"])]+=1;prob_contract[r["probability_contract"]]+=1
    repeat[(r["player"],r["market"])]+=1
    if not r["y"]:
     labels=r["causes"];misscount[str(len(labels))]+=1
     for label in labels:misslabels[label]+=1
  picks=elig[:4];cards.append(sum(x["y"] for x in picks));same_player[str(len({r["player_id"] for r in picks}))]+=1
  count["under_10_confirmed_players"]+=stages["raw_confirmed_players"]<10
  count["4market_card_short"]+=len(pool)<4
  count["confirmed_rows_missing_reach"]+=sum(r.get("starter_evidence")=="CONFIRMED_STARTER" and r.get("reach_probabilities") is None for r in rows)
  count["eligible_rows_excluding_unpublished"]+=len(pool)
# Every matched row grade uses same-game final evidence; no odds claims.
stats=lambda rs:paired_metrics(rs)
def group(rs,key):
 out=collections.defaultdict(list)
 for r in rs:out[key(r)].append(r)
 return {k:stats(v) for k,v in sorted(out.items())}
summary={"counts":dict(count),"excluded_reasons":dict(excluded),"excluded_lead_minutes":{"n":len(no_lineup),"mean":sum(x["lead_min"] for x in no_lineup)/max(1,len(no_lineup)),"within_30":sum(x["lead_min"]<=30 for x in no_lineup),"within_15":sum(x["lead_min"]<=15 for x in no_lineup),"zero_confirmed":sum(x["confirmed_players"]==0 for x in no_lineup)},"excluded_games":no_lineup,"missing_grades":missing,"six_market_rank":{k:stats(v) for k,v in by_rank.items()},"v5_four_market_rank":{k:stats(v) for k,v in new_rank.items()},"v5_four_market_top4_by_market":group(filtered,lambda r:r["market"]),"v5_four_market_all_by_market":{k:stats(v) for k,v in cohorts.items()},"v5_four_market_all_by_probability_band":group(all_pool,lambda r:f"{int(r['p']*10)/10:.1f}"),"top4_thresholds":{k:dict(v) for k,v in threshold.items()},"miss_label_counts":dict(misscount),"miss_labels":dict(misslabels),"top4_same_player_counts":dict(same_player),"top4_card_hit_counts":dict(collections.Counter(cards)),"top4_contracts":dict(prob_contract),"repeats":[[list(k),v] for k,v in repeat.most_common(15)],"not_actual_specialist_served_record":True}
print("NBA_PHASE0 "+json.dumps(summary,separators=(",",":")),flush=True)
