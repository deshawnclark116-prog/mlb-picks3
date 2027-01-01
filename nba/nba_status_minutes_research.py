"""Status/role/recency participation model and residual minutes ablation.
Fixed first-seen candidate population; chronological 2-day embargo.
No live changes, no outcome-derived current availability or roster imputation.
"""
import argparse,collections,datetime as dt,json,math
from pathlib import Path
import numpy as np
from scipy.special import logit
from sklearn.linear_model import LogisticRegression,Ridge
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from nba.nba_threshold_root_research import metrics
from nba.nba_hierarchical_rotation_research import load_games,EVAL_START
from nba.nba_v5_original_audit import original_probability

def tier(status,starter):
    s=status.upper().strip().replace(' ','_')
    if s in ('OUT','INACTIVE','DOUBTFUL'):return 'OUT_OR_DOUBTFUL'
    if s in ('QUESTIONABLE','GTD','GAME_TIME_DECISION','DAY_TO_DAY','DTD'):return 'QUESTIONABLE'
    if s=='PROBABLE':return 'PROBABLE'
    if s in ('ACTIVE','AVAILABLE','HEALTHY','IN','NONE','NOT_LISTED'):
        return 'HEALTHY_LOCKED' if starter=='CONFIRMED_STARTER' else 'HEALTHY_OTHER'
    return 'UNKNOWN_LOCKED' if starter=='CONFIRMED_STARTER' else 'UNKNOWN_OTHER'
TIERS=['OUT_OR_DOUBTFUL','QUESTIONABLE','PROBABLE','HEALTHY_LOCKED','HEALTHY_OTHER','UNKNOWN_LOCKED','UNKNOWN_OTHER']

def load(archive,grades):
    games=load_games(archive,grades);rows=[];all_rows=[];statuses=collections.Counter();seen=set()
    for stamp,tip,g,f,sha in games:
        if f is None:continue
        finals={(str(r['player_id']),r['market']):r for r in f['rows']}
        for a in g['rows']:
            if a.get('market')!='three_pointers_made' or a.get('mean_basis')!='CONDITIONAL_ON_PLAYING':continue
            pid=str(a['player_id']);key=(str(g['game_id']),pid)
            if key in seen:raise ValueError('duplicate player game')
            seen.add(key);r=finals[(pid,a['market'])];played=r['played']
            if abs(float(a['mean'])-float(r['projection']))>.00011 or type(played)!=bool:raise ValueError('grade mismatch')
            s=str(a.get('reported_status') or 'MISSING').upper();e=str(a.get('starter_evidence') or 'MISSING').upper()
            p,reason=original_probability(a);d=tip.date().isoformat();cap=stamp.date().isoformat()
            minutes=float(a['minutes_mean']);actual_m=float(r['minutes_actual']) if played else None
            record=dict(game=key[0],pid=pid,team=str(a['team_id']),date=d,capture=cap,stamp=stamp,tip=tip,played=played,minutes=minutes,actual_m=actual_m,
                        p=float(a['p_active']),status=s,starter=e,tier=tier(s,e),lead=min(1440.,max(0.,(tip-stamp).total_seconds()/60)),
                        threshold=p['whole_projection'] if p else None,cond=p['probability_if_playing'] if p else None,
                        y=int(played and float(r['actual'])>=p['whole_projection']) if p else None)
            all_rows.append(record)
            if stamp>=EVAL_START:rows.append(record);statuses[s]+=1
    # The history index uses no outcomes from less than 2 calendar days before capture.
    # This is reconstructed, not independent evidence of actual publication time.
    past=sorted(all_rows,key=lambda r:(r['date'],r['game'],r['pid']));idx=0;hist=collections.defaultdict(list)
    team_dates=collections.defaultdict(set)
    for r in all_rows:team_dates[r['team']].add(r['date'])
    for r in sorted(all_rows,key=lambda r:(r['capture'],r['game'],r['pid'])):
        co=(dt.date.fromisoformat(r['capture'])-dt.timedelta(days=2)).isoformat()
        while idx<len(past) and past[idx]['date']<=co:
            z=past[idx];idx+=1
            hist[z['pid']].append(z)
        h=hist[r['pid']][-12:];pl=[z for z in h if z['played']]
        r['prior_play']=(sum(z['played'] for z in h)+2)/(len(h)+3)
        r['prior_n']=len(h);r['prior_minutes_residual']=sum(z['actual_m']-z['minutes'] for z in pl)/(len(pl)+4) if pl else 0.
        # Previous team game seen in forecast archive, not an assertion of true rest.
        before=[d for d in team_dates[r['team']] if d<r['date']]
        r['archive_b2b']=bool(before and (dt.date.fromisoformat(r['date'])-dt.date.fromisoformat(max(before))).days==1)
        r['archive_prior_team_seen']=bool(before)
        # Time-to-tip, status and minutes all from frozen original.
    return rows,statuses

def design(r,stage):
    l=float(logit(np.clip(r['p'],1e-6,1-1e-6)))
    base=[l,float(r['starter']=='CONFIRMED_STARTER'),float(r['starter']=='CONFIRMED_NONSTARTER')]
    if stage==0:return base
    t=[float(r['tier']==v) for v in TIERS]
    out=base+t+[l*v for v in t]+[r['minutes']/30.,math.log1p(r['lead'])/6.,float(r['archive_b2b']),float(r['archive_prior_team_seen'])]
    if stage==1:return out
    return out+[float(logit(np.clip(r['prior_play'],1e-5,1-1e-5))),r['prior_n']/12.,r['prior_minutes_residual']/10.]

def fit_cv(rows):
    d=np.array([r['date'] for r in rows]);y=np.array([r['played'] for r in rows],int)
    k=np.array([r['threshold'] or 0 for r in rows]);cond=np.array([r['cond'] if r['cond'] is not None else np.nan for r in rows]);hit=np.array([r['y'] if r['y'] is not None else -1 for r in rows])
    p=np.array([r['p'] for r in rows]);m=np.array([r['minutes'] for r in rows]);actual=np.array([r['actual_m'] if r['actual_m'] is not None else np.nan for r in rows])
    X=[np.array([design(r,i) for r in rows]) for i in range(3)]
    certified=np.array([r['status'] in ('ACTIVE','AVAILABLE','OUT','INACTIVE','DOUBTFUL','QUESTIONABLE','PROBABLE','GTD','GAME_TIME_DECISION') for r in rows])
    certified_shrunk=np.full(len(rows),np.nan);certified_raw_guard=np.full(len(rows),np.nan)
    cert_training_counts=[]
    plays={a:np.full(len(rows),np.nan) for a in ('base','status_minutes','status_history')};prob={a:np.full(len(rows),np.nan) for a in ('raw','pooled_control','base','status_minutes','status_history','status_history_condcal')};mpred=np.full(len(rows),np.nan)
    for day in sorted(set(d)):
        cutoff=(dt.date.fromisoformat(day)-dt.timedelta(days=2)).isoformat()
        tr=d<=cutoff;te=d==day;pt=tr&(k>0);pe=te&(k>0)
        if pt.sum()<200 or len(set(hit[pt]))<2 or len(set(y[tr]))<2 or not pe.any():continue
        # Same prior-date universe as previous control; all 3PM player candidates
        # contribute once to play probability regardless of rounded threshold.
        for j,a in enumerate(plays):
            model=make_pipeline(StandardScaler(),LogisticRegression(C=.3,max_iter=1000)).fit(X[j][tr],y[tr])
            pp=model.predict_proba(X[j][te])[:,1];plays[a][te]=pp;prob[a][pe]=plays[a][pe]*cond[pe]
        # Independent certified stratum: shrink a regularized status model
        # toward raw p_play; train only on prior certified outcomes. No
        # threshold optimization or hindsight choice on the evaluation rows.
        ct=tr&certified;ce=te&certified
        certified_raw_guard[te]=np.where(certified[te],p[te],plays['status_history'][te])
        certified_shrunk[te]=certified_raw_guard[te]
        if ce.any():
            cert_training_counts.append(int(ct.sum()))
            if ct.sum()>=60 and min(sum(y[ct]),sum(1-y[ct]))>=10:
                fc=make_pipeline(StandardScaler(),LogisticRegression(C=.05,max_iter=1000)).fit(X[1][ct],y[ct])
                pc=fc.predict_proba(X[1][ce])[:,1]
                certified_shrunk[ce]=.5*p[ce]+.5*pc
        z=logit(np.clip(p*cond,1e-6,1-1e-6))
        prob['raw'][pe]=p[pe]*cond[pe]
        prob['pooled_control'][pe]=LogisticRegression(C=1,max_iter=1000).fit(z[pt,None],hit[pt]).predict_proba(z[pe,None])[:,1]
        ct=pt&(y==1);xx=np.c_[logit(np.clip(cond,1e-6,1-1e-6)),k==2,k>=3]
        cc=LogisticRegression(C=1,max_iter=1000).fit(xx[ct],hit[ct]).predict_proba(xx[pe])[:,1]
        prob['status_history_condcal'][pe]=plays['status_history'][pe]*cc
        mt=tr&(y==1)&np.isfinite(actual);me=te&(y==1)
        if mt.sum()>=200:
            residual=make_pipeline(StandardScaler(),Ridge(alpha=100)).fit(X[2][mt],actual[mt]-m[mt])
            mpred[me]=np.clip(m[me]+residual.predict(X[2][me]),0,60)
    valid=np.isfinite(prob['pooled_control']);av=np.isfinite(plays['status_history'])
    if valid.sum()!=2703:raise ValueError('chronological threshold cohort changed '+str(valid.sum()))
    out={a:metrics(v[valid],hit[valid]) for a,v in prob.items()}
    ap={'raw':metrics(p[av],y[av]),**{a:metrics(v[av],y[av]) for a,v in plays.items()}}
    ap['certified_raw_guard']=metrics(certified_raw_guard[av],y[av]);ap['certified_shrunk']=metrics(certified_shrunk[av],y[av])
    per={}
    for t in TIERS:
        q=np.array([r['tier']==t for r in rows]);mask=q&av
        if mask.any():per[t]=dict(n=int(mask.sum()),raw=metrics(p[mask],y[mask]),corrected=metrics(plays['status_history'][mask],y[mask]),floor_075=int(np.sum(np.isclose(p[mask],.75))))
    # Only explicit reported statuses count as certified; a missing player
    # or NOT_LISTED is not proof of clearance. Evaluate exactly common rows.
    cohorts={}
    for name,mask in [('certified',av&certified),('uncertified',av&~certified),('certified_uncertain',av&certified&np.isin([r['tier'] for r in rows],['QUESTIONABLE','PROBABLE','OUT_OR_DOUBTFUL']))]:
        if mask.any():
            cohort=dict(n=int(mask.sum()),played=int(y[mask].sum()),raw=metrics(p[mask],y[mask]),corrected=metrics(plays['status_history'][mask],y[mask]),raw_guard=metrics(certified_raw_guard[mask],y[mask]),certified_shrunk=metrics(certified_shrunk[mask],y[mask]))
            cohorts[name]=cohort
    def ll(x):
        z=np.clip(x,1e-6,1-1e-6);return -hit*np.log(z)-(1-hit)*np.log1p(-z)
    ci={};days=sorted(set(d[valid]));rng=np.random.default_rng(9);b=rng.integers(len(days),size=(2000,len(days)))
    for name,pv in prob.items():
        diff=ll(pv)-ll(prob['pooled_control']);a=np.array([[diff[valid&(d==day)].sum(),sum(valid&(d==day))] for day in days]);q=a[b].sum(1)
        ci[name]=np.quantile(q[:,0]/q[:,1],[.025,.975]).tolist()
    mm=np.isfinite(mpred);mr=dict(n=int(mm.sum()),V5=float(np.mean(abs(m[mm]-actual[mm]))),residual=float(np.mean(abs(mpred[mm]-actual[mm]))))
    return dict(probability=out,availability=ap,tiers=per,certification_cohorts=cohorts,certified_training_counts=cert_training_counts,cluster_ll_vs_pooled=ci,played_minutes=mr,full_intent_n=int(valid.sum()),
                archived_team_game_b2b_proxy=True,deep_bench_bucket_not_imposed=True,verified_matchup_features=False,promotion_eligible=False)

def run(archive,grades):
    rows,statuses=load(archive,grades)
    if len(rows)!=5348 or sum(r['threshold'] is not None for r in rows)!=3055:raise ValueError('prior cohort changed')
    result=fit_cv(rows);result['status_counts']=dict(statuses);result['candidate_n']=len(rows)
    return result
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--archive',required=True);p.add_argument('--grades',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    r=run(a.archive,a.grades);Path(a.out).write_text(json.dumps(r,indent=2));print('NBA_STATUS_MINUTES',json.dumps(r,sort_keys=True))
