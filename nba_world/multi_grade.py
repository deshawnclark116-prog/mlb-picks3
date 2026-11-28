"""Compare immutable prospective WORLD forecasts on identical events.

First frozen box and direct forecasts are primary; later injury observation
is a separate arm. No posttip replacement, no target changes, no live picks.
Every final game is fetched once, reconciled, and shared across all arms.
"""
import argparse,collections,hashlib,json
from pathlib import Path
from nba_world.data import MARKETS,stamp
from nba_world.prospective import get
from nba_world.prospective_grade import final
from nba_world.evaluate import mean,boot
from nba_world.paired_prospective import compare as incumbent_compare,metrics as incumbent_metrics

SOURCES={
 "box":("box/nba_world_prospective.json","581047b1558229beb521af2d5a3f62122de5b7c7272e5059f35273679cccb9e6"),
 "direct":("direct/nba_world_direct_prospective.json","d93af550a51e9fdbf3399c1358d9f016f2ae3195aae460529bdc0289c9bd5b4f"),
 "injury":("injury/nba_world_injury_shadow.json","aa3e8df741b167e830cb7e68823087f51d586ab12e5c74ac8cc7a70513fa5233"),
}
def load(root):
    out={}
    for model,(name,sha) in SOURCES.items():
        raw=(Path(root)/name).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=sha:raise ValueError("immutable hash mismatch "+model)
        doc=json.loads(raw)
        if doc["schema"]!="NBA_WORLD_PROSPECTIVE_FIRST_V1":raise ValueError("schema "+model)
        by={}
        for g in doc["games"]:
            gid=str(g["game_id"])
            if gid in by or stamp(g["forecast_at_utc"])>=stamp(g["tipoff_utc"]):raise ValueError("duplicate or late forecast "+model)
            seen=set()
            for r in g["rows"]:
                key=(str(r["player_id"]),r["market"])
                if key in seen:raise ValueError("duplicate row")
                seen.add(key)
                if r["market"] not in MARKETS:raise ValueError("unknown market")
            by[gid]=g
        out[model]=by
    return out
def score_game(game,box):
    rows=[]
    for r in game["rows"]:
        pid=str(r["player_id"]);m=r["market"];actual=box.get(pid)
        if actual and str(actual["team"])!=str(r["team_id"]):raise ValueError("team mismatch")
        y=actual[m] if actual else 0
        k=r["own_target"];p=r["own_target_probability"]
        rows.append({"game":str(game["game_id"]),"pid":pid,"market":m,"y":y,"played":actual is not None,
          "projection":r["projection"],"p_active":r["p_active"],"target":k,"p":p,
          "hit":int(actual is not None and y>=k) if k>0 else None,
          "rank":r.get("rank"),"injury_rank":r.get("injury_gated_rank"),
          "survival":r["conditional_reach_1_to_K"]})
    return rows
def own_metrics(rows,rank="rank"):
    result={}
    for m in MARKETS:
        rr=[r for r in rows if r["market"]==m];pl=[r for r in rr if r["played"]]
        ft=[r for r in rr if r["p"] is not None]
        result[m]={"n":len(rr),"played":len(pl),"mae":mean([abs(r["projection"]-r["y"]) for r in pl]),
            "brier":mean([(r["p"]-r["hit"])**2 for r in ft]),
            "active_brier":mean([(r["p_active"]-int(r["played"]))**2 for r in rr])}
    top={}
    for n in (4,10):
        sel=[r for r in rows if r[rank] is not None and r[rank]<=n]
        top[n]={"n":len(sel),"hits":sum(r["hit"] for r in sel),"rate":mean([r["hit"] for r in sel]),
                "avg_target_by_market":{m:mean([r["target"] for r in sel if r["market"]==m]) for m in MARKETS},
                "market_counts":dict(collections.Counter(r["market"] for r in sel))}
    return {"markets":result,"top":top}
def fixed_compare(base,challenger):
    b={(r["game"],r["pid"],r["market"]):r for r in base}
    c={(r["game"],r["pid"],r["market"]):r for r in challenger}
    rows=[]
    for key in sorted(b.keys()&c.keys()):
        a,x=b[key],c[key]
        if a["y"]!=x["y"] or a["played"]!=x["played"]:raise ValueError("different outcome")
        k=a["target"]
        if a["p"] is None or not 0<k<=len(x["survival"]):continue
        rows.append({**a,"new_p":x["survival"][k-1]*x["p_active"],"new_projection":x["projection"]})
    metrics={}
    for m in MARKETS:
        rr=[r for r in rows if r["market"]==m];pl=[r for r in rr if r["played"]]
        metrics[m]={"n":len(rr),"old_brier":mean([(r["p"]-r["hit"])**2 for r in rr]),
             "new_brier":mean([(r["new_p"]-r["hit"])**2 for r in rr]),
             "gain_ci":boot([(r["game"],(r["p"]-r["hit"])**2-(r["new_p"]-r["hit"])**2) for r in rr]),
             "old_mae":mean([abs(r["projection"]-r["y"]) for r in pl]),
             "new_mae":mean([abs(r["new_projection"]-r["y"]) for r in pl])}
    by=collections.defaultdict(list)
    for r in rows:
        if r["rank"] is not None:by[r["game"]].append(r)
    top={}
    for n in (4,10):
        top[n]={}
        for policy in ("rank","p","new_p"):
            s=[r for rr in by.values() for r in sorted(rr,key=lambda r:(r[policy] if policy=="rank" else -r[policy],r["pid"],r["market"]))[:n]]
            top[n][policy]={"n":len(s),"hits":sum(r["hit"] for r in s),"rate":mean([r["hit"] for r in s])}
    return {"same_events":len(rows),"only_base_rows":len(b.keys()-c.keys()),"only_challenger_rows":len(c.keys()-b.keys()),
            "markets":metrics,"top":top}
def run(root,fetch=get,incumbent_root=None):
    docs=load(root);ids=sorted(set().union(*(set(v) for v in docs.values())))
    rows={k:[] for k in docs};pending=[];errors={};receipts={};complete=[]
    cache={}
    for gid in ids:
        games={m:d[gid] for m,d in docs.items() if gid in d}
        if len({stamp(g["tipoff_utc"]) for g in games.values()})!=1:
            errors[gid]="tipoff disagreement";continue
        try:
            body,r=fetch("summary?event="+gid)
            cache[gid]=(body,r)
            comp=(body.get("header",{}).get("competitions") or [{}])[0]
            if str(comp.get("id"))!=gid:raise ValueError("wrong game identity")
            box=final(body)
            if box is None:pending.append(gid);continue
            temp={m:score_game(g,box) for m,g in games.items()}
            for m,rr in temp.items():rows[m].extend(rr)
            receipts[gid]=r;complete.append(gid)
        except Exception as e:errors[gid]=str(e)
    same=sorted(set.intersection(*(set(v) for v in docs.values())))
    paired={m:[r for r in rr if r["game"] in same] for m,rr in rows.items()}
    incumbent={}
    if incumbent_root:
        def cached(endpoint):
            gid=endpoint.split("=")[-1]
            if gid not in cache:raise ValueError("missing shared final observation")
            return cache[gid]
        for m,doc in docs.items():
            paired_rows=[];missing=collections.Counter();timing=[];failures={}
            for gid in complete:
                if gid not in doc:continue
                try:
                    rr,mm,pp,_,tt=incumbent_compare({"games":[doc[gid]]},incumbent_root,fetch=cached)
                    if pp:raise ValueError("shared final changed unexpectedly")
                    paired_rows.extend(rr);missing.update(mm);timing.extend(tt)
                except Exception as exc:failures[gid]=str(exc)
            incumbent[m]={"all_pretip":incumbent_metrics(paired_rows),
                "within_30_minutes":incumbent_metrics([r for r in paired_rows if r["matched_time"]]),
                "missing":dict(missing),"errors":failures,"timing":timing,
                "warning":"archived V5 first forecasts, not certified current production market-specific route"}
    return {"schema":"NBA_WORLD_PROSPECTIVE_MULTI_GRADE_V1","complete_games":complete,"pending_games":pending,"errors":errors,
        "own_target_descriptive":{m:own_metrics(rr) for m,rr in rows.items()},
        "injury_gate_descriptive":own_metrics(rows["injury"],"injury_rank"),
        "same_box_targets":fixed_compare(paired["box"],paired["direct"]),
        "same_direct_targets":fixed_compare(paired["direct"],paired["box"]),
        "source_receipts":receipts,"rows":rows,"incumbent_same_targets":incumbent,
        "limits":["own target comparisons are descriptive only","first box and direct forecasts differ in capture time",
         "injury forecast is later than initial direct forecast","no automatic promotion or production changes"]}
def main():
    p=argparse.ArgumentParser();p.add_argument("--root",required=True);p.add_argument("--out",required=True);p.add_argument("--incumbent");a=p.parse_args()
    report=run(a.root,incumbent_root=a.incumbent);Path(a.out).write_text(json.dumps(report,indent=2))
    print("MULTI_GRADE",json.dumps({k:v for k,v in report.items() if k not in ("rows","source_receipts")}),flush=True)
if __name__=="__main__":main()
