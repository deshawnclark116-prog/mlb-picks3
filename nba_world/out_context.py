"""Roster-state intervention test for the frozen WORLD distribution model.

Compare exactly the same players and targets with vs without archived OUT
teammates in roster context. Historical outcome records never determine who
is removed. Removed players are excluded from BOTH arms of this test so
the result measures teammate-context effects, not the trivial DNP gate.
No parameter training, threshold changes or production updates.
"""
import argparse,collections,datetime as dt,hashlib,json
from pathlib import Path
import joblib,numpy as np,sklearn
from nba_world.data import read,archives,teams,date,stamp,MARKETS
from nba_world.distribution import RoleState,rows_for,distribution,logit
from nba_world.reconcile import load,reconcile
from nba_world.evaluate import boot,mean
SHA="3caea3424745e501b379877e6b6aaa74d90da6d7028485ab0f7e111d06831c2d"
def roster_states(orig,ts):
    states={t:{} for t in ts}
    for r in orig["rows"]:
        t=str(r.get("team_id"));p=str(r["player_id"])
        if t not in states:continue
        states[t].setdefault(p,set()).add(str(r.get("reported_status") or "UNKNOWN"))
    # Conflicting evidence must not exclude a player.
    removed={t:{p for p,status in states[t].items() if status=={"OUT"}} for t in ts}
    all_roster={t:list(states[t]) for t in ts}
    adjusted={t:[p for p in all_roster[t] if p not in removed[t]] for t in ts}
    return all_roster,adjusted,removed
def infer(g,h,rosters,fitted):
    raw=rows_for(g,h,rosters);ids=list(raw)
    if not ids:return {}
    x=np.stack([raw[p][0] for p in ids])
    av,ac,mins,models,reg,cal,_=fitted
    pa=ac.predict_proba(logit(av.predict_proba(x)[:,1])[:,None])[:,1]
    mu=np.stack([m.predict(x) for m in reg],axis=1).clip(min=0);mn=mins.predict(x)
    probs=[]
    for j,m in enumerate(models):
        q=distribution(m,x,j)
        probs.append(cal[j].predict_proba(logit(q.ravel())[:,None])[:,1].reshape(q.shape))
    return {p:{"mu":mu[i],"pa":float(pa[i]),"mn":float(mn[i]),"q":[probs[j][i] for j in range(4)],"raw":raw[p]} for i,p in enumerate(ids)}
def replay(games,ar,fitted):
    h=RoleState();i=0;ledger=load();rows=[];audit=collections.Counter();conf=[]
    for g,orig,gr in ar:
        gid=str(g["game_id"]);cutoff=stamp(orig["forecast_at_utc"]).date()-dt.timedelta(days=1)
        while i<len(games) and date(games[i])<cutoff:h.add(games[i]);i+=1
        ts=teams(g);allr,adjusted,removed=roster_states(orig,ts)
        if not any(removed.values()):audit["games_no_reported_out"]+=1;continue
        if any(len(adjusted[t])<5 for t in ts):audit["roster_too_small"]+=1;continue
        owner={p:t for t,ps in adjusted.items() for p in ps}
        old=infer(g,h,allr,fitted);new=infer(g,h,adjusted,fitted)
        audit["games_with_out"]+=1;audit["removed_players"]+=sum(map(len,removed.values()))
        for t in ts:
            if removed[t]:audit["teams_with_out"]+=1
            for p in removed[t]:
                # Outcome used ONLY for post-hoc evidence error count.
                if old[p]["raw"][1]:audit["removed_but_played"]+=1
        for r in gr["rows"]:
            pid=str(r["player_id"]);m=r["market"]
            if m not in MARKETS or pid not in new or pid not in old:continue
            a,b=old[pid],new[pid];j=MARKETS.index(m);_,active,y,mn=b["raw"]
            ok,actual,c=reconcile(ledger,gid,pid,m,float(y[j]),r.get("actual"),active,bool(r["played"]))
            audit["verified_corrections"]+=int(c)
            if not ok:conf.append([gid,pid,m]);continue
            t=owner[pid];rec={"game":gid,"pid":pid,"market":m,"played":bool(active),"y":actual,"actual_minutes":mn,
                 "old_mu":float(a["mu"][j]),"new_mu":float(b["mu"][j]),"old_mn":a["mn"],"new_mn":b["mn"],
                 "old_active":a["pa"],"new_active":b["pa"],"own_team_out":bool(removed[t]),
                 "opponent_out":bool(removed[ts[1-ts.index(t)]]),"rank":r.get("frontend_rank")}
            k=r.get("whole_projection");cp=r.get("reach_probability")
            if k and cp is not None and 0<int(k)<=len(a["q"][j]):
                k=int(k);rec.update(hit=int(active and actual>=k),target=k,
                   old_p=float(a["q"][j][k-1]*a["pa"]),new_p=float(b["q"][j][k-1]*b["pa"]),
                   common_p=float(b["q"][j][k-1]*a["pa"]))
            rows.append(rec)
    return rows,dict(audit),conf
def summarize(rows):
    out={}
    for cohort,rr in (("all_affected_games",rows),("own_team_out",[r for r in rows if r["own_team_out"]]),
                       ("opponent_only",[r for r in rows if not r["own_team_out"] and r["opponent_out"]])):
        markets={}
        for m in MARKETS:
            z=[r for r in rr if r["market"]==m];pl=[r for r in z if r["played"]];ft=[r for r in z if "hit" in r]
            markets[m]={"n":len(z),"played":len(pl),"fixed_target_n":len(ft),
                "mae":{k:mean([abs(r[k]-r["y"]) for r in pl]) for k in ("old_mu","new_mu")},
                "brier":{k:mean([(r[k]-r["hit"])**2 for r in ft]) for k in ("old_p","new_p","common_p")},
                "mae_gain_ci":boot([(r["game"],abs(r["old_mu"]-r["y"])-abs(r["new_mu"]-r["y"])) for r in pl]),
                "brier_gain_ci":boot([(r["game"],(r["old_p"]-r["hit"])**2-(r["new_p"]-r["hit"])**2) for r in ft]),
                "mean_abs_projection_change":mean([abs(r["old_mu"]-r["new_mu"]) for r in z])}
        by=collections.defaultdict(list)
        for r in rr:
            if r["rank"] is not None and "hit" in r:by[r["game"]].append(r)
        top={}
        for n in (4,10):
            top[n]={}
            for k in ("old_p","new_p","common_p"):
                chosen=[r for z in by.values() for r in sorted(z,key=lambda r:(-r[k],r["pid"],r["market"]))[:n]]
                top[n][k]={"n":len(chosen),"hits":sum(r["hit"] for r in chosen),"rate":mean([r["hit"] for r in chosen])}
        pts=[r for r in rr if r["market"]=="points"];pl=[r for r in pts if r["played"]]
        out[cohort]={"games":len({r["game"] for r in rr}),"markets":markets,"top":top,
            "minutes_mae":{k:mean([abs(r[k]-r["actual_minutes"]) for r in pl]) for k in ("old_mn","new_mn")},
            "availability_brier":{k:mean([(r[k]-int(r["played"]))**2 for r in pts]) for k in ("old_active","new_active")}}
    return out
def main():
    p=argparse.ArgumentParser();p.add_argument("--games",action="append",required=True)
    p.add_argument("--archive",required=True);p.add_argument("--grades",required=True)
    p.add_argument("--checkpoint",required=True);p.add_argument("--out",required=True);a=p.parse_args()
    raw=Path(a.checkpoint).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=SHA:raise ValueError("wrong frozen checkpoint")
    saved=joblib.load(a.checkpoint)
    if saved["schema"]!="NBA_WORLD_DISTRIBUTION_CHECKPOINT_V1" or saved["sklearn_version"]!=sklearn.__version__:
        raise ValueError("checkpoint compatibility")
    games=read(a.games);ar,skip=archives(games,a.archive,a.grades,"2026-11-01")
    rows,audit,conf=replay(games,ar,saved["fitted"])
    out={"schema":"NBA_WORLD_OUT_CONTEXT_V1","checkpoint_sha256":SHA,"archive_games":len(ar),
         "rows":len(rows),"audit":audit,"conflicts":conf,"skips":skip,"metrics":summarize(rows),
         "promotion_allowed":False,"production_changed":False,
         "limits":["November exploratory archive, not prospective","OUT evidence from original archived model source labels, not independently recertified",
         "comparison excludes OUT players from both arms","the adjusted roster matches prior retrospective direct test; full roster baseline is a new diagnostic",
         "no learned parameter change or new probability multiplier"]}
    Path(a.out).write_text(json.dumps(out,indent=2));print(json.dumps(out,indent=2),flush=True)
if __name__=="__main__":main()
