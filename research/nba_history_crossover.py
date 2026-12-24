"""Prospective H1/H2 immutable research payload; no estimation or historical grading."""
from __future__ import annotations
from collections import Counter
from research.nba_shared_live_smoke import external,probability,whole,OWNER
from nba.nba_shared_availability import utc
import datetime as dt
def game(doc,gid):
    gs=[g for g in doc["games"] if str(g["game_id"])==gid]
    if len(gs)!=1:raise ValueError("NBA_H_CROSSOVER_GAME_MISSING")
    return gs[0]
def keys(g):
    r={(str(x["team_id"]),str(x["player_id"]),x["market"]):x for x in g["rows"]}
    if len(r)!=len(g["rows"]):raise ValueError("NBA_H_CROSSOVER_DUPLICATE_ROW")
    return r
def roster(g):
    return {str(t):sorted(str(x["player_id"]) for x in rows) for t,rows in g["source_roster"].items()}
def identities(rows):
    return {(t,p) for t,p,m in rows}
def participation(rows):
    p={}
    for (t,pid,m),r in rows.items():
        k=(t,pid);v=float(r["p_active"])
        if k in p and abs(p[k]-v)>1e-9:raise ValueError("NBA_H_INCONSISTENT_PLAYER_AVAILABILITY")
        p[k]=v
    return p
def export(row,m,target):
    if row is None:return None
    p=float(row["p_active"]);mu=float(row["mean"])/p if m=="V3" and p else float(row["mean"])
    act=row["reported_status"]!="OUT" and p>0
    native=whole(float(row["mean"]))
    return {"active":act,"p_plays":p,"reported_status":row["reported_status"],"mu_cond":mu if act else None,
            "mu_uncond":float(row["mean"]) if m=="V3" else mu*p,
            "native_target":native,"native_target_basis":"UNCONDITIONAL_MEAN" if m=="V3" else "CONDITIONAL_MEAN",
            "native_conditional_probability":probability(row,m,native) if act else None,
            "fixed_target_conditional_probability":probability(row,m,target) if act and target is not None else None,
            "conditional_minutes_mean":row.get("eval_conditional_minutes_mean"),"points_evaluation":row.get("points_evaluation") if act else None}
def card_stats(receipt):
    def summarize(xs):
        ids=[tuple(r["key"][:2]) for r in xs]
        return {"rows":[{"key":r["key"],"model":r["model"],"target":r["targets"],"probabilities":r["probabilities"]} for r in xs],
                "markets":dict(Counter(r["key"][2] for r in xs)),"repeat_player":len(ids)!=len(set(ids))}
    return {c:summarize(xs) for c,xs in receipt["cards"].items()}
def compare_game(gid,h1,h2,r1,r2,history,envelope,prior_team=None):
    g1={m:game(d,gid) for m,d in h1.items()};g2={m:game(d,gid) for m,d in h2.items()}
    if g1["V3"]["forecast_at_utc"]!=g2["V3"]["forecast_at_utc"] or g1["V3"]["seed_source_sha256"]!=g2["V3"]["seed_source_sha256"]:
        raise ValueError("NBA_H_CROSSOVER_CLOCK_OR_SEED_CHANGED")
    if roster(g1["V3"])!=roster(g2["V3"]):raise ValueError("NBA_H_CROSSOVER_ROSTER_CHANGED")
    if any(d.get("shared_availability_sha256")!=envelope["sha256"] for d in [*h1.values(),*h2.values()]):
        raise ValueError("NBA_H_CROSSOVER_AVAILABILITY_CHANGED")
    if any(h1[m]["model_version"]!=h2[m]["model_version"] for m in ("V3","V4")):
        raise ValueError("NBA_H_CROSSOVER_MODEL_CHANGED")
    before=utc(g1["V3"]["forecast_at_utc"])-dt.timedelta(hours=12)
    out={};gaps={};prior_team=prior_team or {}
    pv5=participation(keys(g2["V5"]))
    for m in ("V3","V4"):
        a,b=keys(g1[m]),keys(g2[m]);pa,pb=participation(a),participation(b)
        shared=sorted(set(pa)&set(pb)&set(pv5))
        gap=[{"team_id":t,"player_id":p,"p_h1":pa[t,p],"p_h2":pb[t,p],"p_v5":pv5[t,p],
              "h1_gap_ge10pp":abs(pa[t,p]-pv5[t,p])>=.1-1e-10,"h2_gap_ge10pp":abs(pb[t,p]-pv5[t,p])>=.1-1e-10} for t,p in shared]
        gaps[m]={"matched_player_ids":len(gap),"h1_ge10pp":sum(x["h1_gap_ge10pp"] for x in gap),
                 "h2_ge10pp":sum(x["h2_gap_ge10pp"] for x in gap),
                 "resolved_ge10pp":sum(x["h1_gap_ge10pp"] and not x["h2_gap_ge10pp"] for x in gap),"rows":gap}
        pairs=[]
        for k in sorted(set(a)|set(b)):
            t,p,market=k
            ext=external(history,p,market,before,gid) if market in OWNER else None
            target=ext["target"] if ext else None
            x,y=export(a.get(k),m,target),export(b.get(k),m,target)
            pairs.append({"key":k,"player":(b.get(k) or a[k])["player"],"cohort":"MATCHED" if x is not None and y is not None else "H2_ONLY" if y is not None else "H1_ONLY",
                          "both_play_probability_positive":bool(x and y and x["active"] and y["active"]),"fixed_external_target":ext,
                          "user_supplied_regime_team":t in ("23","27"),"last_prior_season_team":prior_team[p][1] if p in prior_team else None,
                          "team_changed_since_prior_season":prior_team[p][1]!=t if p in prior_team else None,"H1":x,"H2":y})
        out[m]={"matched_rows":len(set(a)&set(b)),"h2_only_rows":len(set(b)-set(a)),"h1_only_rows":len(set(a)-set(b)),
                "h2_only_players":sorted(identities(b)-identities(a)),"h1_only_players":sorted(identities(a)-identities(b)),"rows":pairs}
    return {"schema":"NBA_HISTORY_SOURCE_CROSSOVER_V1","game_id":gid,"tipoff_utc":g2["V3"]["tipoff_utc"],
            "v3_same_asof_utc":g2["V3"]["forecast_at_utc"],"v3_seed_sha256":g2["V3"]["seed_source_sha256"],
            "fixed_target_policy":"external lagged 10 played games, 12h before common V3 forecast; no sportsbook line",
            "H1_history":h1["V3"]["research_history_source_audit"],"H2_history":h2["V3"]["research_history_source_audit"],
            "rows_by_model":out,"v5_participation_gap":gaps,"cards":{"H1":card_stats(r1),"H2":card_stats(r2)},
            "notes":["V4 identical pinned training history and estimator; only V3 backbone input changes.",
                     "Market-independent points diagnostics include source native conditional distributions.",
                     "Regime flag is supplied by collaborator, not independently verified. V5 is one unchanged reference, not rerun for H1.",
                     "Same clock and seed do not ensure individual random draws match after candidate set changes.",
                     "Grade fixed targets separately from native targets. No odds, no promotion."]}
