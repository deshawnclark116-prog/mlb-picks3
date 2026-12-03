"""Read-only model forensic audit. No prediction or parameter changes."""
import argparse,collections,datetime as dt,json,math
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo
from nba.nba_top4_independent_audit import collect
from nba.nba_v4_backtest import load
ET=ZoneInfo("America/New_York")
STAT={"points":"pts","rebounds":"reb","assists":"ast","three_pointers_made":"tpm"}
def day(v):return dt.datetime.fromisoformat(v.replace("Z","+00:00")).astimezone(ET).date().isoformat()
def describe(h,market):
    if len(h)<12:return {"flags":["insufficient_raw_history"],"n":len(h)}
    old=h[-12:-4];recent=h[-4:]
    def m(x,k):return mean(p[k] for p in x)
    def rate(x,k):return sum(p[k] for p in x)/max(1,sum(p["min"] for p in x))
    def ratio(a,b):return a/b if b>0 else None
    minutes=ratio(m(recent,"min"),m(old,"min"))
    key="tpa" if market=="three_pointers_made" else STAT[market]
    opp=ratio(rate(recent,key),rate(old,key))
    flags=[]
    if minutes is not None and minutes<=.85:flags.append("minutes_down")
    if opp is not None and opp<=.8:flags.append("attempt_rate_down" if key=="tpa" else "stat_rate_down")
    a=sum(p["tpa"] for p in recent);b=sum(p["tpa"] for p in old)
    pct=sum(p["tpm"] for p in recent)/a if a else None
    old_pct=sum(p["tpm"] for p in old)/b if b else None
    if market=="three_pointers_made" and a>=20 and b>=30 and pct-old_pct<=-.15:flags.append("conversion_down")
    if len(set(str(p["team"]) for p in old+recent))>1:flags.append("team_change_history")
    return {"n":len(h),"flags":flags or ["no_screen_flag"],"recent_min":m(recent,"min"),"older_min":m(old,"min"),"minute_ratio":minutes,"opportunity_ratio":opp,"recent_rate":rate(recent,key),"older_rate":rate(old,key),"recent_3pa":a,"older_3pa":b,"recent_3pct":pct,"older_3pct":old_pct}
def metrics(rows,p="p"):
    if not rows:return {"n":0}
    return {"n":len(rows),"hits":sum(r["y"] for r in rows),"expected":sum(r[p] for r in rows),"hit_rate":mean(r["y"] for r in rows),"mean_p":mean(r[p] for r in rows),"mean_residual":mean(r["y"]-r[p] for r in rows),"brier":mean((r["y"]-r[p])**2 for r in rows)}
def clean(v):
    if isinstance(v,float) and not math.isfinite(v):return None
    if isinstance(v,dict):return {k:clean(x) for k,x in v.items()}
    if isinstance(v,(list,tuple)):return [clean(x) for x in v]
    return v
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--root",default=".");ap.add_argument("--scorecard",required=True);ap.add_argument("--out",required=True);a=ap.parse_args()
    root=Path(a.root)
    raw=load([root/"nba/data/nba_v4_games_2026_27.jsonl"])
    hist=collections.defaultdict(list)
    for g in sorted(raw,key=lambda g:(g["date"],g["game_id"])):
        for p in g["players"]:
            if p["min"]>0:hist[str(p["id"])].append({**p,"day":day(g["date"]),"game":str(g["game_id"])})
    def rawprior(pid,d):return [p for p in hist[pid] if p["day"]<d]
    games,coverage=collect(root,"last")
    # Prior only, one observation per game/player/market/target. Grade history
    # used only if its game day is strictly before the current game day.
    past=collections.defaultdict(list);events=[];byday=collections.defaultdict(list)
    for g in games:byday[g["day"]].append(g)
    for d,gs in sorted(byday.items()):
        for g in gs:
            for i,r in enumerate(g["rows"]):
                key=(r["id"],r["market"],r["k"])
                prev=past[key][-4:]
                rec=len(prev)==4 and sum(not x["y"] for x in prev)>=3 and mean(x["p"] for x in prev)>=.55
                s=describe(rawprior(r["id"],d),r["market"])
                events.append({"game":g["id"],"day":d,"id":r["id"],"name":r["player"],"market":r["market"],"target":r["k"],"p":r["p"],"y":r["y"],"played":r["played"],"selected":i<4,"confirmed":r["confirmed"],"prior_count":len(prev),"prior_misses":sum(not x["y"] for x in prev),"repeat_alert":rec,"screen":s})
        for g in gs:
            for r in g["rows"]:
                past[(r["id"],r["market"],r["k"])].append({"game":g["id"],"day":d,"y":r["y"],"p":r["p"]})
    latest=json.loads(Path(a.scorecard).read_text())
    cases=[]
    for g in latest["games"]:
        d=day(g["tipoff_utc"])
        for r in g["cards"]["combined"]:
            if r["y"]:continue
            pid=str(r["player_id"]);m=r["market"];h=rawprior(pid,d)
            prev=[x for x in past[(pid,m,r["target"])] if x["day"]<d][-4:]
            actual=next((p for p in hist[pid] if p["game"]==g["game_id"]),None)
            cases.append({"game":g["game_id"],"name":r["player"],"id":pid,"market":m,"target":r["target"],"actual":r["actual"],"combined_p":r["combined"],"original_p":r["incumbent"],"eligible":g["eligible"],"confirmed":g["confirmed"],"prior_eligible":prev,"screen":describe(h,m),"raw_actual":{k:actual[k] for k in ["min","tpa","tpm","reb","ast","fga"]} if actual else None})
    groups={}
    for market in [*STAT,"all"]:
        for selected in [False,True]:
            arows=[r for r in events if (market=="all" or r["market"]==market) and (not selected or r["selected"])]
            g={"all":metrics(arows),"repeat_alert":metrics([r for r in arows if r["repeat_alert"]]),"repeat_no_alert_comparable":metrics([r for r in arows if r["prior_count"]==4 and not r["repeat_alert"]])}
            for flag in ["minutes_down","attempt_rate_down","conversion_down","stat_rate_down","no_screen_flag","insufficient_raw_history"]:
                g[flag]=metrics([r for r in arows if flag in r["screen"]["flags"]])
            groups[market+("_top4" if selected else "_all")]=g
    # Original V5 repeat residuals, not a challenger training set.
    repeat=[]
    for key,rs in past.items():
        if len(rs)<4:continue
        last=rs[-4:]
        if sum(not r["y"] for r in last)>=3 and mean(r["p"] for r in last)>=.55:
            pid,m,k=key;repeat.append({"id":pid,"name":hist[pid][-1]["name"] if hist[pid] else pid,"market":m,"target":k,"recent":last,"expected":sum(x["p"] for x in last),"hits":sum(x["y"] for x in last),"last_day":last[-1]["day"]})
    out={"schema":"NBA_RECURRING_MISS_DIAGNOSTIC_V1","model_effect":"NONE","coverage":coverage,"raw_games":len(raw),"archive_games":len(games),"eligible_events":len(events),"date_range":[min(byday),max(byday)] if byday else [],"thresholds":{"repeat":"3+ misses of prior 4 same-target eligible predictions, mean p >= .55","raw":"last 4 played games vs preceding 8; minutes ratio <=.85; attempts or stat per-minute ratio <=.80; 3PT accuracy decrease >=15pp with 20 recent and 30 older attempts"},"limitations":["retrospective consulted archive; no promotion","same-player repeated events correlated; no independence-based p-values","last archive only, may not represent exact browser card","stat rate for assists/rebounds is an output proxy, not independently observed opportunity","no shot-quality or potential-assist source; flags not causal"],"groups":groups,"repeat_watchlist":sorted(repeat,key=lambda r:(r["last_day"],r["expected"]-r["hits"]),reverse=True),"latest_combined_misses":cases}
    Path(a.out).write_text(json.dumps(clean(out),indent=2,allow_nan=False))
    print(json.dumps({"coverage":coverage,"games":len(games),"events":len(events),"groups":groups,"repeat_n":len(repeat),"cases":cases},default=str),flush=True)
if __name__=="__main__":main()
