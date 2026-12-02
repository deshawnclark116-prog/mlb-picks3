#!/usr/bin/env python3
"""Read-only late pretip public-board recovery from Git commit history.
Commit timestamp is a publication proxy, NOT a cryptographically verified
browser exposure timestamp. Never modify the original grade or archive.
Use current four-market rule on historical board versions (not historical UI).
"""
import argparse,collections,json,os,urllib.request,urllib.parse
from datetime import timedelta
from pathlib import Path
from nba.nba_top4_independent_audit import select,stamp,score,audit,ET
from nba.nba_v4_backtest import load
from nba.nba_independent_no_hindsight_opportunity_lab import STATS
PATH="docs/nba_v5_latest/latest.json"
def get(url,token=None):
    headers={"User-Agent":"nba-research-audit","Accept":"application/vnd.github+json"}
    if token:headers["Authorization"]="Bearer "+token
    with urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=60) as r:
        return json.load(r)
def commit_valid(g,c):
    try:
        gen=stamp(g["forecast_at_utc"]);tip=stamp(g["tipoff_utc"]);published=stamp(c)
    except (KeyError,ValueError,TypeError):return False
    # Require margin for publication lag; do not treat a post-tip rebase
    # commit as proven pretip even when its internal forecast time is early.
    return gen<=published<tip-timedelta(minutes=2) and gen>=tip-timedelta(hours=12)
def candidates(repo,since,until,max_commits):
    token=os.getenv("GH_TOKEN")
    page=1;out=[]
    while len(out)<max_commits:
        q=urllib.parse.urlencode({"sha":"main","path":PATH,"since":since,"until":until,"per_page":100,"page":page})
        batch=get(f"https://api.github.com/repos/{repo}/commits?"+q,token)
        out.extend(batch)
        if len(batch)<100:break
        page+=1
    return out[:max_commits]
def self_test():
    g={"forecast_at_utc":"2026-12-01T23:45:00Z","tipoff_utc":"2026-12-02T00:00:00Z"}
    assert commit_valid(g,"2026-12-01T23:50:00Z")
    assert not commit_valid(g,"2026-12-02T00:01:00Z")
    assert not commit_valid(g,"2026-12-01T23:44:00Z")
    assert not commit_valid(g,"2026-12-01T23:59:00Z")
    print("PASS: commit timing, source forecast timing and conservative two-minute publication buffer")
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--root",default=".");ap.add_argument("--repo",default="deshawnclark116-prog/mlb-picks3")
    ap.add_argument("--since",default="2026-11-20T00:00:00Z");ap.add_argument("--until",default="2026-12-02T23:59:59Z")
    ap.add_argument("--max-commits",type=int,default=100);ap.add_argument("--out",default="nba_public_board_recovery_report.json")
    ap.add_argument("--self-test",action="store_true");a=ap.parse_args();self_test()
    if a.self_test:return
    root=Path(a.root);raw=load([root/"nba/data/nba_v4_games_2025_26.jsonl.gz",root/"nba/data/nba_v4_games_2026_27.jsonl"])
    finals={str(g["game_id"]):g for g in raw}
    commits=candidates(a.repo,a.since,a.until,a.max_commits)
    best={};counts=collections.Counter()
    for c in commits:
        sha=c["sha"];ct=c["commit"]["committer"]["date"];counts["commits"]+=1
        try:doc=get(f"https://raw.githubusercontent.com/{a.repo}/{sha}/{PATH}")
        except Exception as exc:
            counts["unreadable_commits"]+=1;print("SOURCE_UNREADABLE",sha,type(exc).__name__,flush=True);continue
        for g in doc.get("games",[]):
            gid=str(g["game_id"])
            if gid not in finals:counts["no_local_final"]+=1;continue
            if not commit_valid(g,ct):counts["invalid_time"]+=1;continue
            final=finals[gid]
            if str(final["home"]["id"])!=str(g["home_id"]) or str(final["away"]["id"])!=str(g["away_id"]):
                counts["team_identity_mismatch"]+=1;continue
            lookup={str(p["id"]):p for p in final["players"] if p["min"]>0}
            grade=[]
            for r in g["rows"]:
                m=r.get("market")
                if m not in STATS:continue
                pid=str(r["player_id"]);p=lookup.get(pid)
                if p and str(p["team"])!=str(r["team_id"]):
                    counts["player_team_mismatch"]+=1;p=None
                grade.append({"player_id":pid,"market":m,"played":bool(p),"actual":p[STATS[m]] if p else None,
                              "minutes_actual":p["min"] if p else None})
            rows=select(g,{"rows":grade})
            if len(rows)<4:counts["short_card"]+=1;continue
            tip=stamp(g["tipoff_utc"])
            rec={"id":gid,"day":tip.astimezone(ET).date().isoformat(),"tip":g["tipoff_utc"],
                 "commit":sha,"commit_utc":ct,"forecast_utc":g["forecast_at_utc"],
                 "lead_minutes":(tip-stamp(g["forecast_at_utc"])).total_seconds()/60,
                 "rows":rows}
            old=best.get(gid)
            if not old or stamp(rec["commit_utc"])>stamp(old["commit_utc"]):best[gid]=rec
    games=sorted(best.values(),key=lambda g:(g["day"],g["tip"]))
    late=[g for g in games if g["lead_minutes"]<15]
    confirmed=[g for g in games if all(r["confirmed"] for r in g["rows"][:4])]
    existing=set()
    from nba.nba_top4_independent_audit import collect
    old,_=collect(root,"last")
    existing={g["id"] for g in old if len(g["rows"])>=4}
    new=[g for g in games if g["id"] not in existing]
    def brief(gs):
        return {"games":len(gs),"top4":score([r for g in gs for r in g["rows"][:4]])}
    out={"status":"GIT_COMMIT_TIME_PROXY_NOT_BROWSER_PROOF","production_changes":False,
         "since":a.since,"until":a.until,"commit_limit":a.max_commits,"counts":dict(counts),
         "recovered":audit(games),"late_under15":brief(late),"confirmed_only_cards":brief(confirmed),
         "previously_missing_cards":brief(new),"paired_archive_overlap":len(games)-len(new),
         "sources":[{k:v for k,v in g.items() if k!="rows"} for g in games]}
    Path(a.out).write_text(json.dumps(out,indent=2))
    print("BOARD_RECOVERY",json.dumps({k:v for k,v in out.items() if k!="sources"}),flush=True)
if __name__=="__main__":main()
