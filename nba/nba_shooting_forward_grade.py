#!/usr/bin/env python3
"""Grade first-seen research cards against completed box scores only.
Do not replace original targets, cards or receipts. DNP is separately
reported; official player-performance hit rate is played-only.
"""
import argparse,json,hashlib,math,collections
from datetime import datetime,timezone
from pathlib import Path
from nba.nba_v4_backtest import load
STATS={"points":"pts","rebounds":"reb","assists":"ast","three_pointers_made":"tpm"}
ARMS={"p":"incumbent","blend":"blend","factorized":"factorized","direct":"direct"}
def sha(r):return hashlib.sha256(json.dumps(r,sort_keys=True,separators=(",",":")).encode()).hexdigest()
def stamp(t):
    d=datetime.fromisoformat(t.replace("Z","+00:00"))
    if d.tzinfo is None:raise ValueError("missing timezone")
    return d
def rowkey(r):return (str(r["player_id"]),r["market"],r["target"])
def validate(r):
    original=dict(r);digest=original.pop("receipt_sha256")
    if sha(original)!=digest:raise ValueError("receipt hash mismatch")
    if not stamp(r["source_forecast_utc"])<=stamp(r["created_utc"])<=stamp(r["persisted_utc"])<stamp(r["tipoff_utc"]):
        raise ValueError("invalid receipt timestamps")
    lookup={rowkey(x):x for x in r["rows"]}
    if len(lookup)!=len(r["rows"]):raise ValueError("duplicate rows")
    for row in r["rows"]:
        if str(row["team_id"]) not in (str(r["home_id"]),str(r["away_id"])):raise ValueError("wrong team")
        if row["market"] not in STATS or row["target"]<1:raise ValueError("invalid target")
        for k in ARMS.values():
            if not math.isfinite(row[k]) or not 0<=row[k]<=1:raise ValueError("invalid probability")
    for k,field in ARMS.items():
        card=[tuple(x) for x in r["cards"][k]]
        if len(card)!=4 or len(set(card))!=4 or any(x not in lookup for x in card):
            raise ValueError("invalid frozen card")
        if any(lookup[a][field]<lookup[b][field] for a,b in zip(card,card[1:])):
            raise ValueError("invalid card ranking")
        if min(lookup[x][field] for x in card)<max((v[field] for x,v in lookup.items() if x not in card),default=0):
            raise ValueError("not actual top four")
    return lookup,digest
def grade(r,g):
    rows,digest=validate(r)
    if g is None:return None
    if str(g["home"]["id"])!=str(r["home_id"]) or str(g["away"]["id"])!=str(r["away_id"]):raise ValueError("game identity mismatch")
    ps={str(p["id"]):p for p in g["players"] if p["min"]>0}
    outcomes={}
    for k,row in rows.items():
        p=ps.get(k[0])
        if p is not None and str(p["team"])!=str(row["team_id"]):raise ValueError("player team mismatch")
        outcomes[k]={"player_id":k[0],"market":k[1],"target":k[2],"played":p is not None,
                     "actual":p[STATS[k[1]]] if p is not None else None}
    def metrics(key,arm):
        y=outcomes[key];p=rows[key][arm];hit=int(y["played"] and y["actual"]>=key[2])
        return {**y,"p":p,"hit":hit if y["played"] else None,"dnp_inclusive_brier":(p-hit)**2}
    return {"schema":"NBA_SHOOTING_FORWARD_GRADE_V1","game_id":r["game_id"],"receipt_sha256":digest,
       "graded_at_utc":datetime.now(timezone.utc).isoformat(),"cards":{k:[metrics(tuple(x),arm) for x in r["cards"][k]] for k,arm in ARMS.items()},
       "all_rows":{arm:[metrics(x,arm) for x in rows] for arm in ARMS.values()}}
def stats(rows):
    if not rows:return {"n":0}
    active=[r for r in rows if r["played"]];hits=sum(r["hit"] for r in active)
    return {"n":len(rows),"played":len(active),"dnp":len(rows)-len(active),"hits":hits,
        "played_only_hit_rate":hits/len(active) if active else None,
        "dnp_inclusive_brier":sum(r["dnp_inclusive_brier"] for r in rows)/len(rows)}
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--state",required=True);ap.add_argument("--games",action="append",required=True);a=ap.parse_args()
    root=Path(a.state)/"nba_research_forward";orig=root/"originals";dest=root/"grades";dest.mkdir(parents=True,exist_ok=True)
    finals={str(g["game_id"]):g for g in load(a.games)}
    cards=collections.defaultdict(list);allrows=collections.defaultdict(list);new=0;pending=0
    for fp in sorted(orig.glob("*.json")):
        r=json.loads(fp.read_text());_,digest=validate(r)
        path=dest/fp.name
        if path.exists():
            g=json.loads(path.read_text())
            if g["receipt_sha256"]!=digest:raise ValueError("existing grade mismatch")
        else:
            g=grade(r,finals.get(str(r["game_id"])))
            if g is None:pending+=1;continue
            with path.open("x") as f:json.dump(g,f,indent=2,sort_keys=True)
            new+=1
        for k,v in g["cards"].items():cards[k].extend(v)
        for k,v in g["all_rows"].items():allrows[k].extend(v)
    out={"new":new,"pending":pending,"grades":len(list(dest.glob("*.json"))),
         "top4":{k:stats(v) for k,v in cards.items()},"same_targets":{k:stats(v) for k,v in allrows.items()},
         "primary_candidate":"blend","promotion_allowed":False}
    print("NBA_FORWARD_GRADING",json.dumps(out),flush=True)
if __name__=="__main__":main()
