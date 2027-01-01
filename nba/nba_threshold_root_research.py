"""Read-only V5 conditional-vs-intent probability and roster coverage diagnostic."""
import argparse,collections,json,datetime as dt
from pathlib import Path
import numpy as np
from scipy.special import logit
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from nba.nba_hierarchical_rotation_research import load_games,EVAL_START
from nba.nba_v5_original_audit import original_probability

def metrics(p,y):
    p=np.asarray(p,float); y=np.asarray(y,float)
    q=np.clip(p,1e-6,1-1e-6)
    return dict(n=len(y),mean_p=float(p.mean()),observed=float(y.mean()),
        brier=float(np.mean((p-y)**2)),ll=float(np.mean(-y*np.log(q)-(1-y)*np.log1p(-q))),
        auc=float(roc_auc_score(y,p)) if len(set(y))==2 else None)

def group(k):return min(3,k)

def fit_forward(rows):
    # Partial pooling: global logit slope/intercept and regularized line offsets.
    y=np.array([r['y'] for r in rows]);p=np.array([r['intent'] for r in rows])
    d=np.array([r['date'] for r in rows]);k=np.array([group(r['k']) for r in rows])
    x=logit(np.clip(p,1e-6,1-1e-6))
    X=np.c_[x,k==2,k==3];out=np.full(len(y),np.nan);pooled=out.copy();fits=[]
    for day in sorted(set(d)):
        cutoff=(dt.date.fromisoformat(day)-dt.timedelta(days=2)).isoformat()
        tr=d<=cutoff;te=d==day
        if tr.sum()<200 or len(set(y[tr]))<2:continue
        f=LogisticRegression(C=1.,max_iter=1000).fit(X[tr],y[tr]);out[te]=f.predict_proba(X[te])[:,1]
        g=LogisticRegression(C=1.,max_iter=1000).fit(X[tr,:1],y[tr]);pooled[te]=g.predict_proba(X[te,:1])[:,1]
        fits.append(dict(date=day,n=int(tr.sum()),intercept=float(f.intercept_[0]),coefficients=f.coef_[0].tolist()))
    valid=np.isfinite(out)
    if not valid.any():return {}
    def report(m):
        return {a:metrics(v[m],y[m]) for a,v in [('V5',p),('V5_cal_pooled',pooled),('V5_cal_by_line',out)]}
    return dict(overall=report(valid),by_line={str(i):report(valid&(k==i)) for i in (1,2,3) if (valid&(k==i)).any()},
                train_fits=fits,loss="full_intent",embargo_days=2,prospective=False)

def factorized(rows,availability):
    # All candidate-player rows train participation, including zero rounded thresholds.
    # Conditional over is fit on actually played prior records only.
    from scipy.special import logit
    y=np.asarray([r['y'] for r in rows]);d=np.asarray([r['date'] for r in rows]);k=np.asarray([group(r['k']) for r in rows])
    p=np.asarray([r['p_active'] for r in rows]);q=np.asarray([r['cond'] for r in rows])
    av_d=np.asarray([r['date'] for r in availability]);av_y=np.asarray([r['played'] for r in availability])
    def xplay(r):
        return [float(logit(np.clip(r['p_active'],1e-6,1-1e-6))),float(r['starter']=='CONFIRMED_STARTER'),float(r['starter']=='CONFIRMED_NONSTARTER')]
    ax=np.array([xplay(r) for r in availability]);px=np.array([xplay(r) for r in rows])
    cx=np.c_[logit(np.clip(q,1e-6,1-1e-6)),k==2,k==3]
    played=np.array([r['played'] for r in rows],bool)
    pred={name:np.full(len(y),np.nan) for name in ('V5','availability_cal_only','conditional_cal_only','factorized_cal','pooled_intent_cal','by_line_intent_cal')}
    playpred=np.full(len(y),np.nan)
    for day in sorted(set(d)):
        co=(dt.date.fromisoformat(day)-dt.timedelta(days=2)).isoformat()
        tr=d<=co;te=d==day;at=av_d<=co;ct=tr&played
        if tr.sum()<200 or len(set(y[tr]))<2 or len(set(y[ct]))<2 or len(set(av_y[at]))<2:continue
        pa=LogisticRegression(C=1.,max_iter=1000).fit(ax[at],av_y[at]).predict_proba(px[te])[:,1]
        pc=LogisticRegression(C=1.,max_iter=1000).fit(cx[ct],y[ct]).predict_proba(cx[te])[:,1]
        ix=logit(np.clip(p*q,1e-6,1-1e-6)).reshape(-1,1);ixline=np.c_[ix,k==2,k==3]
        pred['V5'][te]=p[te]*q[te];pred['availability_cal_only'][te]=pa*q[te];pred['conditional_cal_only'][te]=p[te]*pc;pred['factorized_cal'][te]=pa*pc
        pred['pooled_intent_cal'][te]=LogisticRegression(C=1.,max_iter=1000).fit(ix[tr],y[tr]).predict_proba(ix[te])[:,1]
        pred['by_line_intent_cal'][te]=LogisticRegression(C=1.,max_iter=1000).fit(ixline[tr],y[tr]).predict_proba(ixline[te])[:,1]
        playpred[te]=pa
    m=np.isfinite(playpred)
    out={name:metrics(v[m],y[m]) for name,v in pred.items()}
    blocks=collections.defaultdict(list)
    def ll(x):return -y*np.log(np.clip(x,1e-6,1-1e-6))-(1-y)*np.log1p(-np.clip(x,1e-6,1-1e-6))
    delta=ll(pred['factorized_cal'])-ll(pred['pooled_intent_cal'])
    for day,z in zip(d[m],delta[m]):blocks[day].append(z)
    a=np.array([[sum(z),len(z)] for z in blocks.values()]);rng=np.random.default_rng(12);b=a[rng.integers(len(a),size=(2000,len(a)))].sum(axis=1)
    return dict(n=int(m.sum()),scores=out,availability_raw=metrics(p[m],played[m]),availability_calibrated=metrics(playpred[m],played[m]),
        factorized_vs_pooled_date_cluster_ci=np.quantile(b[:,0]/b[:,1],[.025,.975]).tolist(),training_population_availability=len(availability),promotion_eligible=False)

def run(archive,grades):
    rows=[];rosters=[];availability=[];ex=collections.Counter();keys=set()
    for stamp,tip,g,f,sha in load_games(archive,grades):
        if stamp<EVAL_START or f is None:continue
        final={(str(r['player_id']),r['market']):r for r in f['rows']}
        teams=collections.defaultdict(list)
        for r in g['rows']:
            if r.get('mean_basis')!='CONDITIONAL_ON_PLAYING':continue
            pid=str(r['player_id']); market=r['market']; gr=final.get((pid,market))
            if gr is None:raise ValueError('missing matched grade')
            if abs(float(gr['projection'])-float(r['mean']))>.00011:raise ValueError('projection mismatch')
            if market=='points':
                teams[str(r['team_id'])].append((float(r['minutes_mean']),float(r['p_active']),float(gr['minutes_actual']) if gr['played'] else 0))
            if market!='three_pointers_made':continue
            key=(str(g['game_id']),pid,market)
            if key in keys:raise ValueError('duplicate')
            keys.add(key);starter=str(r.get('starter_evidence') or '').upper();availability.append(dict(date=tip.date().isoformat(),p_active=float(r['p_active']),played=gr['played'],starter=starter));p,reason=original_probability(r)
            if p is None:ex[reason]+=1;continue
            k=p['whole_projection'];cdf=np.array(r['cdf_lattice']['cdf'],float)
            cond=1-cdf[k-1] if k<=len(cdf) else 0.
            if abs(cond-p['probability_if_playing'])>1e-7:raise ValueError('threshold off by one')
            a=float(gr['actual']) if gr['played'] else None
            if gr['played'] and (a<0 or a!=int(a)):raise ValueError('noninteger actual')
            rows.append(dict(date=tip.date().isoformat(),k=k,played=gr['played'],
                mu=float(r['mean']),a=a,p_active=p['p_active'],cond=cond,intent=p['probability_including_dnp'],
                starter=starter,pzero=float(cdf[0]),cdf_mean=float((1-cdf).sum()),y=int(gr['played'] and a>=k)))
        for tid,rr in teams.items():
            a=np.array(sorted(rr,reverse=True));prior,p,act=a.T
            rosters.append(dict(date=tip.date().isoformat(),n=len(a),prior_cond=float(prior.sum()),
                prior_expected=float(prior@p),top8_expected=float(prior[:8]@p[:8]),actual_candidate=float(act.sum()),actual_top8=float(act[:8].sum()),
                actual_ranks9plus=float(act[8:].sum()),conditional_top8=float(prior[:8].sum())))
    def avg(xs):return float(np.mean(xs))
    def diag(rs):
        played=[r for r in rs if r['played']]
        def prob(r,k):return r[k]
        return dict(full_intent=metrics([r['intent'] for r in rs],[r['y'] for r in rs]),
            played_conditional=metrics([r['cond'] for r in played],[r['y'] for r in played]),
            played_intent_WRONG_BASIS=metrics([r['intent'] for r in played],[r['y'] for r in played]),
            availability_pred=avg([r['p_active'] for r in rs]),availability_actual=avg([r['played'] for r in rs]),
            conditional_mean_residual=avg([r['mu']-r['a'] for r in played]),
            lattice_vs_archived_mean=avg([r['cdf_mean']-r['mu'] for r in played]),
            conditional_zero_mass_pred=avg([r['pzero'] for r in played]),conditional_zero_fraction_actual=avg([r['a']==0 for r in played]))
    return dict(n=len(rows),all_3pm_rows=len(keys),excluded=dict(ex),cohort_game_dates=sorted({r['date'] for r in rows}),
        by_line={str(i):diag([r for r in rows if group(r['k'])==i]) for i in (1,2,3)},forward_line_control=fit_forward(rows),factorized_probability_control=factorized(rows,availability),
        roster=dict(teams=len(rosters),means={k:avg([r[k] for r in rosters]) for k in rosters[0] if k!='date'},
                    below_235=sum(r['actual_candidate']<235 for r in rosters),
                    median_candidates=float(np.median([r['n'] for r in rosters])),
                    regulation_floor_gap_mean=avg([max(0,240-r['actual_candidate']) for r in rosters])),
        count_crps_unchanged_by_threshold_calibration=True,production_changed=False, promotion_eligible=False)
def main():
    p=argparse.ArgumentParser();p.add_argument('--archive',required=True);p.add_argument('--grades',required=True);p.add_argument('--out',required=True)
    a=p.parse_args();r=run(a.archive,a.grades);Path(a.out).write_text(json.dumps(r,indent=2));print('NBA_ROOT_RESEARCH',json.dumps({**r,'forward_line_control':{k:v for k,v in r['forward_line_control'].items() if k!='train_fits'}},sort_keys=True))
if __name__=='__main__':main()
