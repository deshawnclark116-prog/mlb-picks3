"""Fixture regression: instrument the real V3 producer, no model changes or actual-game resimulation."""
import json
import numpy as np
from pathlib import Path
from nba import nba_v3_phase1_engine as engine
source=Path("nba/nba_v3_phase1_engine.py").read_text()
needle="                outputs.append({"
if source.count(needle)!=1:raise RuntimeError("V3 producer changed")
instrument="""                _observed_draws.append({"player_id":m["player_id"],"market":market,
                    "values":vals.copy(),"playing":(minutes[:,j]>0).copy(),"cdf":cdf.copy()})
"""
ns={"_observed_draws":[],"__name__":"v3_contract_fixture"}
exec(compile(source.replace(needle,instrument+needle),"v3_contract_fixture","exec"),ns)
def player(pid,p,minutes,profile):
    return {"player_id":pid,"player":pid,"p_play":p,"minutes_if_playing":minutes,"minutes_sd":5,
       "rates_per_minute":{"points":.52,"rebounds":.18,"assists":.12,"three_pointers_made":.065},
       "shot_profile": {"three_pa_per_minute":.18,"three_pct":.36,"two_pa_per_minute":.27,"two_pct":.52,"fta_per_minute":.13,"ft_pct":.81} if profile else None,
       "new_team_role_unknown":False,"prior_games":10,"profile_games":10 if profile else 0,
       "role_reallocated_expected_minutes":0,"vacated_usage_factor":1,"historical_opportunity_team_id":"1",
       "reported_status":"OUT" if p==0 else "UNKNOWN_NOT_ACTIVE_CERTIFIED"}
teams={"1":[player("A15",.15,18,True),player("A40",.4,25,False),player("A75",.75,30,True),player("A99",.99,34,False),player("A00",0,20,True)],
       "2":[player("B15",.15,18,False),player("B40",.4,25,True),player("B75",.75,30,False),player("B99",.99,34,True),player("B00",0,20,False)]}
args={"asof_utc":"2026-12-23T23:00:00Z","tipoff_utc":"2026-12-24T03:00:00Z","draws":engine.DRAWS}
standard=engine.simulate_matchup("fixture",teams,**args)
audited=ns["simulate_matchup"]("fixture",teams,**args)
assert standard==audited,"instrumentation changed actual output"
rows={(r["player_id"],r["market"]):r for r in audited["rows"]}
max_error=0.;events=0;inactive_nonzero=0;zero_active=0;counts={}
for sample in ns["_observed_draws"]:
    key=(sample["player_id"],sample["market"]);row=rows[key];vals=sample["values"];play=sample["playing"]
    inactive_nonzero+=int(np.count_nonzero(vals[~play]))
    assert np.all(vals[~play]==0)
    n=int(play.sum());counts[sample["player_id"]]=n
    if not n:zero_active+=1;assert row["p_active"]==0;continue
    assert abs(row["p_active"]-n/len(vals))<=5.1e-7
    # Positive target, within native CDF support; compare direct conditional counts vs rounded exported ratio.
    for t in range(1,len(row["cdf_lattice"]["cdf"])):
        direct=float(np.mean(vals[play]>=t))
        exported=(1-row["cdf_lattice"]["cdf"][t-1])/row["p_active"]
        error=abs(direct-exported);max_error=max(error,max_error);events+=1
        assert error<1e-5,(key,t,error)
print("NBA_SAME_DRAW "+json.dumps({"fixture_players":len(counts),"stats":len(rows),"draws":engine.DRAWS,"playing_draw_counts":counts,"zero_active_market_rows":zero_active,"inactive_nonzero_draws":inactive_nonzero,"positive_target_checks":events,"max_absolute_ratio_error":max_error,"instrumented_outputs_identical":standard==audited}))
