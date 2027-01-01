"""Same-input pre-tip shadow capture for the fixed four-market ranking policies.
Uses only old graded training archive + immutable first-seen source game.
No display, production writes, backfill, or claim of simultaneous generation.
The source has to be at most 30 minutes old; generated time is independently
recorded BEFORE actual tip. CI artifacts are trial receipts, not canonical ledger.
"""
import argparse,collections,datetime as dt,hashlib,json,math
from pathlib import Path
import numpy as np
from scipy.special import logit
from nba.nba_four_market_availability_research import collect,datecut,model,lg,CERT,MARKETS
from nba.nba_hierarchical_rotation_research import load_games
from nba.nba_status_minutes_research import design,tier
from nba.nba_v5_original_audit import original_probability
from nba.nba_v5_rank import MEANINGFUL_MIN
UTC=dt.timezone.utc
POLICIES={'raw':(0.,0.,0.),'uncertainty':(.5,0.,0.),'uncertainty_overlap':(.5,.025,.01)}
VERSION='NBA_FACTOR_RANK_V1_FROZEN_JAN01'
def now():return dt.datetime.now(UTC)
def canonical(x):return json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def legal(stamp,tip,t):return stamp<=t<tip and t-stamp<=dt.timedelta(minutes=30)
def ranks(rows):
    pool=[r for r in rows if r['eligible']]
    if len(pool)<4:return None
    out={}
    for name,(lam,pl,tm) in POLICIES.items():
        picks=[]
        for _ in range(4):
            def score(r):
                return r['factorized']-lam*r['uncertainty_proxy']-pl*sum(r['pid']==q['pid'] for q in picks)-tm*sum(r['team']==q['team'] for q in picks)
            picks.append(min([r for r in pool if r not in picks],key=lambda r:(-score(r),-r['original_p_active'],r['player'],r['market'])))
        out[name]=[[q['pid'],q['market'],q['threshold']] for q in picks]
    out['V5']= [[q['pid'],q['market'],q['threshold']] for q in sorted(pool,key=lambda r:(-r['V5'],-r['original_p_active'],r['player'],r['market']))[:4]]
    return out
def historical(archive,grades):
    hist=collections.defaultdict(list);players=collections.defaultdict(list);teamdates=collections.defaultdict(set)
    for stamp,tip,g,f,_ in load_games(archive,grades):
        if f is None:continue
        finals={(str(z['player_id']),z['market']):z for z in f['rows']}
        for a in g['rows']:
            m=a.get('market')
            if a.get('mean_basis')!='CONDITIONAL_ON_PLAYING' or m not in MARKETS:continue
            pid=str(a['player_id']);team=str(a['team_id']);z=finals[pid,m];day=tip.date().isoformat()
            if type(z['played'])!=bool or abs(float(z['projection'])-float(a['mean']))>.00011:raise ValueError('grade mismatch')
            minutes=float(a['minutes_mean']);played=z['played'];actual_m=float(z['minutes_actual']) if played else None
            if played:
                hist[pid,m].append(dict(day=day,actual=float(z['actual']),actual_m=actual_m,minutes=minutes,mu=float(a['mean']),game=str(g['game_id'])))
            if m=='three_pointers_made':
                players[pid].append(dict(day=day,played=played,actual_m=actual_m,minutes=minutes,game=str(g['game_id'])))
                teamdates[team].add(day)
    for pool in (hist,players):
        for v in pool.values():v.sort(key=lambda r:(r['day'],r['game']))
    return hist,players,teamdates
def build_game(pack,av,train,hist,players,teamdates):
    stamp,tip,g,_,sha=pack;cap=stamp.date().isoformat();day=tip.date().isoformat();cut=datecut(cap)
    avtr=[r for r in av if r['date']<=cut]
    if len(avtr)<300 or len({r['played'] for r in avtr})<2:return None,'insufficient_availability_training'
    # The research training head uses prior graded candidates only.
    pa=model([design(r,2) for r in avtr],[r['played'] for r in avtr])
    ct=[r for r in avtr if r['status'] in CERT];cert_fit=None
    if len(ct)>=60 and min(sum(r['played'] for r in ct),sum(not r['played'] for r in ct))>=10:
        cert_fit=model([design(r,1) for r in ct],[r['played'] for r in ct],.05)
    a_rows={};prob={};team_players=collections.defaultdict(list)
    for a in g['rows']:
        if a.get('market')!='three_pointers_made' or a.get('mean_basis')!='CONDITIONAL_ON_PLAYING':continue
        pid=str(a['player_id']);t=str(a['team_id'])
        if pid in a_rows:raise ValueError('duplicate candidate')
        p=float(a['p_active']);minutes=float(a['minutes_mean']);status=str(a.get('reported_status') or 'MISSING').upper();starter=str(a.get('starter_evidence') or 'MISSING').upper()
        h=[r for r in players[pid] if r['day']<=cut][-12:];pl=[r for r in h if r['played']];before=[z for z in teamdates[t] if z<day]
        r=dict(p=p,minutes=minutes,status=status,starter=starter,tier=tier(status,starter),lead=min(1440.,max(0.,(tip-stamp).total_seconds()/60)),
               archive_b2b=bool(before and (dt.date.fromisoformat(day)-dt.date.fromisoformat(max(before))).days==1),archive_prior_team_seen=bool(before),
               prior_play=(sum(z['played'] for z in h)+2)/(len(h)+3),prior_n=len(h),
               prior_minutes_residual=sum(z['actual_m']-z['minutes'] for z in pl)/(len(pl)+4) if pl else 0.)
        pp=float(pa.predict_proba([design(r,2)])[0,1])
        if status in CERT:pp=p if cert_fit is None else .5*p+.5*float(cert_fit.predict_proba([design(r,1)])[0,1])
        a_rows[pid]=r;prob[pid]=pp;team_players[t].append(pid)
    if len(team_players)!=2:return None,'invalid_candidate_roster'
    models={}
    for m in MARKETS:
        tr=[r for r in train if r['market']==m and r['date']<=cut];pl=[r for r in tr if r['played']]
        if len(tr)<200 or len(pl)<150 or len({r['y'] for r in pl})<2:return None,'insufficient_market_training'
        models[m]=[model([r['basic'] for r in pl],[r['y'] for r in pl]),model([r['history'] for r in pl],[r['y'] for r in pl],.15)]
    out=[];seen=set()
    for a in g['rows']:
        m=a.get('market')
        if a.get('mean_basis')!='CONDITIONAL_ON_PLAYING' or m not in MARKETS:continue
        pid=str(a['player_id']);t=str(a['team_id']);key=pid,m
        if key in seen:raise ValueError('duplicate market')
        seen.add(key)
        if pid not in a_rows:return None,'candidate_missing_participation_key'
        px,_=original_probability(a)
        if px is None:continue
        base=a_rows[pid];p=base['p'];minutes=float(a['minutes_mean']);mu=float(a['mean']);k=px['whole_projection'];cond=px['probability_if_playing']
        if abs(float(a['p_active'])-p)>1e-8 or abs(minutes-base['minutes'])>1e-8:raise ValueError('market roster mismatch')
        h=[r for r in hist[pid,m] if r['day']<=cut][-12:];w=.88**np.arange(len(h)-1,-1,-1);n=len(h)
        exposure=sum(wi*z['actual_m'] for wi,z in zip(w,h));pred_exposure=sum(wi*z['minutes'] for wi,z in zip(w,h))
        er=sum(wi*z['actual'] for wi,z in zip(w,h))/max(1,exposure) if h else 0.
        vr=sum(wi*z['mu'] for wi,z in zip(w,h))/max(1,pred_exposure) if h else 0.
        relative=(er-vr)*exposure/(exposure+120.)*minutes/max(1,k)
        residual=sum(wi*(z['actual']-z['mu'])/max(1,z['mu']) for wi,z in zip(w,h))/(sum(w)+4.)
        spread=float(np.std([(z['actual']-z['mu'])/max(1,z['mu']) for z in h])) if n>=3 else 0.
        teammate=sum(a_rows[j]['minutes']*a_rows[j]['p'] for j in team_players[t] if j!=pid)
        basic=[float(lg(cond)),math.log1p(k),minutes/30.,mu/max(1,k)];hf=basic+[n/12.,relative,residual,spread,teammate/240.,float(base['archive_b2b'])]
        q0=float(models[m][0].predict_proba([basic])[0,1]);q1=float(models[m][1].predict_proba([hf])[0,1])
        pp=prob[pid];v0=pp*q0;v1=pp*q1
        risk=.5*min(1.,abs(spread))+.5*(1-n/12.)
        u=abs(v0-v1)+.05*risk+.05*(1-pp)
        eligible=base['status']!='OUT' and p>=.75 and not (a.get('source_roster_recovered') and int(a.get('prior_history_n',0))<5) and k>=MEANINGFUL_MIN[m]
        out.append(dict(pid=pid,team=t,player=str(a.get('player') or pid),market=m,threshold=k,raw_mean=mu,original_p_active=p,estimated_p_active=pp,V5=p*cond,factorized=v0,history=v1,history_blend=.5*(v0+v1),uncertainty_proxy=u,eligible=eligible))
    picks=ranks(out)
    if picks is None:return None,'insufficient_eligible_candidates'
    return dict(game_id=str(g['game_id']),source_sha256=sha,source_forecast_at=stamp.isoformat(),tipoff_utc=tip.isoformat(),training_cutoff_date=cut,rows=out,selection=picks),None
def one_game(pack,av,train,hist,players,teamdates):
    stamp,tip=pack[:2]
    if not legal(stamp,tip,now()):return None,'source_not_currently_eligible'
    r,reason=build_game(pack,av,train,hist,players,teamdates)
    if r is None:return None,reason
    # Real-clock check is mandatory after fitting and before creating the receipt.
    t=now()
    if not legal(stamp,tip,t):return None,'captured_too_late'
    r['generated_at_utc']=t.isoformat()
    return r,None
def run(a):
    t=now();games=load_games(a.live_archive,a.live_grades);live=[p for p in games if p[3] is None and legal(p[0],p[1],t)]
    if not games:raise ValueError('missing or empty source archive')
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True);skips={};saved=[]
    if live:
        av,train,_=collect(a.training_archive,a.training_grades);h,players,teams=historical(a.training_archive,a.training_grades)
        for pack in live:
            r,reason=one_game(pack,av,train,h,players,teams)
            if r is None:skips[str(pack[2]['game_id'])]=reason;continue
            r.update(version=VERSION,model_git_sha=a.model_sha,input_git_sha=a.input_sha,not_production=True,market_odds_available=False,policy_coefficients=POLICIES)
            key=r['game_id']+'-'+r['source_sha256'][:16]
            with (out/(key+'.json')).open('xb') as f:f.write(canonical(r)+b'\n')
            saved.append(key)
    summary=dict(version=VERSION,checked_at_utc=t.isoformat(),available_live_source_games=len(live),saved=saved,skips=skips,all_archived_games=len(games),trial_artifact_only=True,actual_pre_tip_receipts=len(saved),production_changed=False)
    (out/'manifest.json').write_bytes(canonical(summary)+b'\n');print('NBA_PROSPECTIVE_TRIAL',json.dumps(summary,sort_keys=True))
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('live-archive','live-grades','training-archive','training-grades','out','model-sha','input-sha'):p.add_argument('--'+name,required=True)
    run(p.parse_args())
