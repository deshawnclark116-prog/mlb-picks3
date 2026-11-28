"""Frozen-checkpoint calibration and coverage audit, no fit or promotion.

Report conditional and unconditional probabilities separately, retain all
outcomes including DNP, inspect identical archived targets and separately
the model's own targets. Bins and cutoffs are fixed before evaluation.
"""
import argparse,collections,hashlib,json,math
from pathlib import Path
import joblib,sklearn
from nba_world.data import read,archives,MARKETS
from nba_world.distribution import score
from nba_world.evaluate import mean,boot
from nba_world.out_context import SHA
BINS=(0,.4,.5,.6,.65,.7,.75,.8,.85,.9,1.000001)
CUTS=(.5,.6,.65,.7,.75,.8,.85,.9)
MINIMUM=(6,3,2,1)
def stats(rows,pk,hk):
    if not rows:return {"n":0,"hits":0,"mean_p":None,"rate":None,"gap":None,"brier":None,"gap_ci":[None,None]}
    p=[float(r[pk]) for r in rows];y=[int(r[hk]) for r in rows]
    if any(not math.isfinite(x) or not 0<=x<=1 for x in p):raise ValueError("invalid probability")
    return {"n":len(rows),"hits":sum(y),"games":len({r["game"] for r in rows}),
      "mean_p":mean(p),"rate":mean(y),"gap":mean([a-b for a,b in zip(y,p)]),
      "brier":mean([(a-b)**2 for a,b in zip(y,p)]),
      "gap_ci":boot([(r["game"],int(r[hk])-float(r[pk])) for r in rows]),
      "market_counts":dict(collections.Counter(r["market"] for r in rows))}
def audit(rows,pk,hk):
    rows=[r for r in rows if r.get(pk) is not None and r.get(hk) is not None]
    bins=[]
    for a,b in zip(BINS,BINS[1:]):
        z=[r for r in rows if a<=r[pk]<b]
        bins.append({"lower":a,"upper_exclusive":min(b,1.),**stats(z,pk,hk)})
    ece=sum(x["n"]*abs(x["gap"]) for x in bins if x["n"])/len(rows) if rows else None
    cuts={str(c):{**stats([r for r in rows if r[pk]>=c],pk,hk),"coverage":mean([r[pk]>=c for r in rows])} for c in CUTS}
    return {"overall":stats(rows,pk,hk),"ece":ece,"bins":bins,"thresholds":cuts}
def top(rows,pk,hk):
    by=collections.defaultdict(list)
    for r in rows:
        if r.get(pk) is not None and r.get(hk) is not None:by[r["game"]].append(r)
    out={}
    for n in (1,4,10):
        selected=[r for rr in by.values() for r in sorted(rr,key=lambda r:(-r[pk],r["player"],r["market"]))[:n]]
        out[str(n)]={"all":stats(selected,pk,hk),"markets":{m:stats([r for r in selected if r["market"]==m],pk,hk) for m in MARKETS}}
    return out
def main():
    p=argparse.ArgumentParser();p.add_argument("--games",action="append",required=True);p.add_argument("--archive",required=True)
    p.add_argument("--grades",required=True);p.add_argument("--checkpoint",required=True);p.add_argument("--out",required=True);a=p.parse_args()
    if hashlib.sha256(Path(a.checkpoint).read_bytes()).hexdigest()!=SHA:raise ValueError("wrong frozen checkpoint")
    ck=joblib.load(a.checkpoint)
    if ck["schema"]!="NBA_WORLD_DISTRIBUTION_CHECKPOINT_V1" or ck["sklearn_version"]!=sklearn.__version__:raise ValueError("checkpoint mismatch")
    games=read(a.games);ar,skip=archives(games,a.archive,a.grades,"2026-11-01");rows,conf,corr,excluded=score(games,ar,ck["fitted"])
    fixed=[r for r in rows if "hit" in r];ranked=[r for r in fixed if r["rank"] is not None]
    # Own-target cohort deliberately uses fixed eligibility criteria, not
    # a model-selected lower threshold. No claim that these match old targets.
    own=[r for r in rows if r["own_p"] is not None and r["active"]>=.75 and r["own_target"]>=MINIMUM[MARKETS.index(r["market"])]]
    result={"schema":"NBA_WORLD_FROZEN_CALIBRATION_AUDIT_V1","checkpoint_sha256":SHA,"games":len(ar),"rows":len(rows),
      "verified_corrections":corr,"conflicts":conf,"excluded":excluded,"skipped":skip,
      "fixed_targets":{"overall":{k:audit(fixed,k,"hit") for k in ("base_p","p","p_common")},
          "markets":{m:{k:audit([r for r in fixed if r["market"]==m],k,"hit") for k in ("base_p","p","p_common")} for m in MARKETS},
          "top":{k:top(ranked,k,"hit") for k in ("base_p","p","p_common")}},
      "own_targets_descriptive":{"overall":audit(own,"own_p","own_hit"),
           "markets":{m:audit([r for r in own if r["market"]==m],"own_p","own_hit") for m in MARKETS},
           "top":top(own,"own_p","own_hit")},
      "limits":["same November exploratory sample; not prospective","own-target cohort does not apply live minimum history gate",
      "confidence intervals game-clustered; few games can make bins unreliable","no tuning or promotion based on this audit"]}
    Path(a.out).write_text(json.dumps(result,indent=2));print("CALIBRATION_AUDIT",json.dumps({"games":len(ar),
       "rows":len(rows),"conflicts":conf,"fixed_direct":result["fixed_targets"]["overall"]["p"],
       "fixed_old":result["fixed_targets"]["overall"]["base_p"],"fixed_top":result["fixed_targets"]["top"]["p"],
       "own":result["own_targets_descriptive"]["overall"],"own_top":result["own_targets_descriptive"]["top"]}),flush=True)
if __name__=="__main__":main()
