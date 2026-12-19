"""Build the research-only replay inputs from checkout(s) with original archives.

Usage: python opportunity_audit_input.py MAIN_CHECKOUT RANK_STATE_CHECKOUT
"""
import argparse, datetime as dt, json, pathlib
from zoneinfo import ZoneInfo
MARKETS={"points","assists","rebounds","three_pointers_made"}
def _read(p):return json.loads(p.read_text())
def _date(timestamp):return dt.datetime.fromisoformat(timestamp.replace("Z","+00:00")).astimezone(ZoneInfo("America/New_York")).date().isoformat()
def _row(r,override=None,rank=None):
    o=override or {}
    t=o.get("target",r.get("whole_projection"));p=o.get("p",r.get("reach_probability"))
    return {"player":r["player"],"pid":r["player_id"],"m":r["market"],"t":t,"p":p,
       "rank":rank if rank is not None else r.get("frontend_rank"),"y":int(bool(r.get("played")) and r["actual"]>=t) if t and r.get("actual") is not None else 0,
       "actual":r.get("actual"),"played":r.get("played"),"min":r.get("minutes_forecast"),"proj":r.get("projection"),
       "fga":r.get("fga_forecast"),"opp":(r.get("archetype") or {}).get("opportunity_features"),"p10":r.get("p10"),"p90":r.get("p90"),"starter":r.get("starter_evidence")}
def main():
    a=argparse.ArgumentParser();a.add_argument("main",type=pathlib.Path);a.add_argument("rank_state",type=pathlib.Path);a.add_argument("--through",default="2026-12-17");args=a.parse_args()
    archive=args.main/"docs/nba_v5_grades/last";frozen=args.rank_state/"nba_research_forward/rank_shadow_v1/grades"
    originals={p.stem:p for p in frozen.glob("*.json")};full=[];top=[]
    for file in sorted(archive.glob("*.json")):
        g=_read(file);day=_date(g["forecast_at_utc"])
        if day>args.through:continue
        ranked=[_row(r) for r in g["rows"] if r.get("frontend_rank") is not None and r.get("market") in MARKETS]
        ranked=sorted([r for r in ranked if r["t"] and r["p"] is not None],key=lambda x:x["rank"])
        if file.stem in originals:
            fr=_read(originals[file.stem]);lookup={(r["player_id"],r["market"]):r for r in g["rows"]};rows=[]
            for i,r in enumerate(fr["models"]["original"]):
                m=_row(lookup[r["player_id"],r["market"]],r,i+1);m["y"]=r["y"];rows.append(m)
            top.append({"id":file.stem,"day":fr["day"],"frozen":True,"rows":rows})
        else:
            d={"id":file.stem,"day":day,"frozen":False,"rows":ranked}
            full.append(d);top.append({**d,"rows":ranked[:10]})
    for name,rows in [("nba_audit_input.jsonl",top),("nba_audit_full.jsonl",full)]:
        with open(name,"w") as f:
            for g in rows:f.write(json.dumps(g)+"\n")
        print(name,len(rows))
if __name__=="__main__":main()
