"""Chronological NBA four-core full-intent ablation, frozen exact thresholds.
Participation is trained once per player-game; conditional reach only on
played earlier rows. No inferred live injuries, odds or production writes.
"""
import argparse,collections,datetime as dt,json,math
from pathlib import Path
import numpy as np
from scipy.special import logit
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from nba.nba_hierarchical_rotation_research import load_games,EVAL_START,MARKETS
from nba.nba_status_minutes_research import load,design
from nba.nba_v5_original_audit import original_probability
from nba.nba_threshold_root_research import metrics
from nba.nba_v5_rank import MEANINGFUL_MIN

def lg(p):return logit(np.clip(p,1e-6,1-1e-6))
def loss(p,y):
    p=np.clip(p,1e-6,1-1e-6)
    return -y*np.log(p)-(1-y)*np.log1p(-p)
def model(X,y,C=.3):
    return make_pipeline(StandardScaler(),LogisticRegression(C=C,max_iter=1000)).fit(X,y)
def datecut(s):return (dt.date.fromisoformat(s)-dt.timedelta(days=2)).isoformat()
CERT={'ACTIVE','AVAILABLE','OUT','INACTIVE','DOUBTFUL','QUESTIONABLE','PROBABLE','GTD','GAME_TIME_DECISION'}

def collect(archive,grades):
    av,_=load(archive,grades);avmap={(r['game'],r['pid']):r for r in av}
    if len(avmap)!=5348:raise ValueError('availability comparator changed')
    rows=[];hist=[];excluded=collections.Counter();seen=set()
    for stamp,tip,g,f,sha in load_games(archive,grades):
        if f is None:continue
        finals={(str(r['player_id']),r['market']):r for r in f['rows']};source={}
        for a in g['rows']:
            if a.get('mean_basis')!='CONDITIONAL_ON_PLAYING' or a['market'] not in MARKETS:continue
            pid=str(a['player_id']);m=a['market'];key=(pid,m)
            z=finals[key];played=z['played']
            if type(played)!=bool or abs(float(a['mean'])-float(z['projection']))>.00011:raise ValueError('grade mismatch')
            rec=dict(game=str(g['game_id']),pid=pid,team=str(a['team_id']),market=m,date=tip.date().isoformat(),capture=stamp.date().isoformat(),
                     played=played,mu=float(a['mean']),p=float(a['p_active']),minutes=float(a['minutes_mean']),
                     actual=float(z['actual']) if played else None,actual_m=float(z['minutes_actual']) if played else None,
                     archetype=str((a.get('archetype') or {}).get('role_class','UNKNOWN')),rank=a.get('frontend_rank'))
            if played and (rec['actual']<0 or rec['actual']!=int(rec['actual']) or rec['actual_m']<=0):raise ValueError('invalid actual')
            hist.append(rec)
            if stamp<EVAL_START:continue
            avrow=avmap[(rec['game'],pid)]
            if abs(avrow['p']-rec['p'])>1e-8 or avrow['played']!=played:raise ValueError('market participation mismatch')
            k=(rec['game'],pid,m)
            if k in seen:raise ValueError('duplicate key')
            seen.add(k)
            px,reason=original_probability(a)
            if px is None:excluded[reason]+=1;continue
            rank_eligible=(str(a.get('reported_status','')).upper()!='OUT' and rec['p']>=.75 and
                           not (a.get('source_roster_recovered') and int(a.get('prior_history_n',0))<5)
                           and px['whole_projection']>=MEANINGFUL_MIN[m])
            rec.update(k=px['whole_projection'],cond=px['probability_if_playing'],y=int(played and rec['actual']>=px['whole_projection']),rank_eligible=rank_eligible,player=str(a.get('player') or pid))
            rows.append(rec)
    # The archive labels each played outcome explicitly. Absence of a row is
    # not imputed as zero and no actual minutes from the target enter features.
    if len(seen)!=21392 or len(rows)!=17729:raise ValueError(f'frozen four-core cohort changed: {len(seen)} / {len(rows)}')
    past=sorted(hist,key=lambda r:(r['date'],r['game'],r['pid'],r['market']));idx=0;player=collections.defaultdict(list);team=collections.defaultdict(list)
    all_av=sorted(av,key=lambda r:(r['date'],r['game'],r['pid']))
    by_team_game=collections.defaultdict(list)
    for a in all_av:by_team_game[a['game'],a['team']].append(a)
    for r in sorted(rows,key=lambda r:(r['capture'],r['game'],r['pid'],r['market'])):
        cutoff=datecut(r['capture'])
        while idx<len(past) and past[idx]['date']<=cutoff:
            z=past[idx];idx+=1
            if z['played']:
                player[z['pid'],z['market']].append(z)
                team[z['team'],z['market']].append(z)
        h=player[r['pid'],r['market']][-12:]
        # Residual mean and rate shifts are based solely on prior played records.
        weights=.88**np.arange(len(h)-1,-1,-1);n=len(h)
        exposure=sum(w*z['actual_m'] for w,z in zip(weights,h))
        pred_exposure=sum(w*z['minutes'] for w,z in zip(weights,h))
        est_rate=sum(w*z['actual'] for w,z in zip(weights,h))/max(1,exposure) if h else 0.
        v5_rate=sum(w*z['mu'] for w,z in zip(weights,h))/max(1,pred_exposure) if h else 0.
        shrink=exposure/(exposure+120.)
        relative=(est_rate-v5_rate)*shrink*r['minutes']/max(1,r['k'])
        residual=sum(w*(z['actual']-z['mu'])/max(1,z['mu']) for w,z in zip(weights,h))/(sum(weights)+4.)
        spread=float(np.std([(z['actual']-z['mu'])/max(1,z['mu']) for z in h])) if n>=3 else 0.
        # Team context is pregame expected roster minutes, not realized roster.
        roster=by_team_game[r['game'],r['team']]
        teammate=sum(z['minutes']*z['p'] for z in roster if z['pid']!=r['pid'])
        r['basic']=[float(lg(r['cond'])),math.log1p(r['k']),r['minutes']/30.,r['mu']/max(1,r['k'])]
        r['history']=r['basic']+[n/12.,relative,residual,spread,teammate/240.,float(avmap[r['game'],r['pid']]['archive_b2b'])]
    return av,rows,excluded

def run(archive,grades):
    av,rows,excluded=collect(archive,grades)
    ad=np.array([r['date'] for r in av]);ac=np.array([r['capture'] for r in av]);ay=np.array([r['played'] for r in av],int)
    ap=np.array([r['p'] for r in av]);cert=np.array([r['status'] in CERT for r in av])
    X=np.array([design(r,2) for r in av]);XS=np.array([design(r,1) for r in av]);avidx={(r['game'],r['pid']):i for i,r in enumerate(av)}
    d=np.array([r['date'] for r in rows]);cap=np.array([r['capture'] for r in rows]);y=np.array([r['y'] for r in rows]);played=np.array([r['played'] for r in rows])
    raw=np.array([r['p']*r['cond'] for r in rows]);q=np.array([r['cond'] for r in rows]);market=np.array([r['market'] for r in rows]);ids=np.array([avidx[r['game'],r['pid']] for r in rows])
    xb=np.array([r['basic'] for r in rows]);xh=np.array([r['history'] for r in rows])
    # Exact comparison uses each receipt calendar cutoff, not future tip date.
    # Training by capture day with two-day outcome embargo.
    names=['V5','pooled_cal','line_cal','factorized','factorized_role_history','factorized_history_blend50']
    pred={k:np.full(len(rows),np.nan) for k in names}
    cpred={k:np.full(len(rows),np.nan) for k in ['V5_conditional','conditional_line','conditional_history']}
    pa=np.full(len(av),np.nan);folds={}
    for day in sorted(set(cap)):
        co=datecut(day);at=ad<=co;ae=ac==day
        if at.sum()<300 or len(set(ay[at]))<2:continue
        p=model(X[at],ay[at]).predict_proba(X[ae])[:,1];pa[ae]=p
        ct=at&cert;ce=ae&cert
        pa[ce]=ap[ce]
        if ct.sum()>=60 and min(sum(ay[ct]),sum(1-ay[ct]))>=10 and ce.any():
            pc=model(XS[ct],ay[ct],C=.05).predict_proba(XS[ce])[:,1];pa[ce]=.5*ap[ce]+.5*pc
        for m in MARKETS:
            train=(d<=co)&(market==m);test=(cap==day)&(market==m);ct=train&played
            if train.sum()<200 or ct.sum()<150 or not test.any() or len(set(y[ct]))<2:continue
            if not np.isfinite(pa[ids[test]]).all():raise ValueError('participation missing')
            line=np.c_[lg(raw),xb[:,1]]
            pred['V5'][test]=raw[test]
            pred['pooled_cal'][test]=model(lg(raw[train])[:,None],y[train],1.).predict_proba(lg(raw[test])[:,None])[:,1]
            pred['line_cal'][test]=model(line[train],y[train],.3).predict_proba(line[test])[:,1]
            # The history head adds lagged realized rate/residual and role
            # context on the conditional side, independent of DNP modelling.
            pc0=model(xb[ct],y[ct],.3).predict_proba(xb[test])[:,1]
            pc1=model(xh[ct],y[ct],.15).predict_proba(xh[test])[:,1]
            pred['factorized'][test]=pa[ids[test]]*pc0
            pred['factorized_role_history'][test]=pa[ids[test]]*pc1
            pred['factorized_history_blend50'][test]=pa[ids[test]]*(.5*pc0+.5*pc1)
            cpred['V5_conditional'][test]=q[test];cpred['conditional_line'][test]=pc0;cpred['conditional_history'][test]=pc1
            folds.setdefault(day,{})[m]=int(test.sum())
    valid=np.isfinite(pred['pooled_cal'])
    if not all(np.array_equal(np.isfinite(v),valid) for v in pred.values()):raise ValueError('paired parity')
    def report(mask):
        if not mask.any():return None
        scores={k:metrics(v[mask],y[mask]) for k,v in pred.items()};ci={};days=sorted(set(d[mask]))
        if len(days)>4:
            idx=np.random.default_rng(20270101).integers(len(days),size=(2000,len(days)))
            for k,v in pred.items():
                z=loss(v,y)-loss(pred['pooled_cal'],y)
                a=np.array([[z[mask&(d==day)].sum(),sum(mask&(d==day))] for day in days]);b=a[idx].sum(1)
                ci[k]=np.quantile(b[:,0]/b[:,1],[.025,.975]).tolist()
        pl=mask&played
        return dict(n=int(mask.sum()),dates=len(days),scores=scores,delta_vs_pooled_cal_ci=ci,
                    played_conditional={k:metrics(v[pl],y[pl]) for k,v in cpred.items()} if pl.any() else None)
    # Ranking is a different estimand from common-key log loss. Pick exactly
    # four per complete game from the identical predeclared core market pool.
    # All selections use the original eligibility/thresholds; no odds claim.
    groups=collections.defaultdict(list)
    for i,r in enumerate(rows):
        if valid[i] and r['rank_eligible']:groups[r['game']].append(i)
    groups={g:ix for g,ix in groups.items() if len(ix)>=4}
    rank_scores={};rank_blocks=collections.defaultdict(dict)
    for arm in ('V5','pooled_cal','factorized','factorized_history_blend50','factorized_role_history'):
        picks=[];by_market=collections.Counter();by_rank=collections.defaultdict(list)
        for game,ix in groups.items():
            keys=sorted(ix,key=lambda i:(-pred[arm][i],-rows[i]['p'],rows[i]['player'],rows[i]['market']))[:4]
            picks.extend(keys)
            for j,i in enumerate(keys):by_rank[j+1].append(y[i]);by_market[rows[i]['market']]+=1
            rank_blocks[arm][game]=(int(y[keys].sum()),rows[keys[0]]['date'])
        if not picks:continue
        rank_scores[arm]=dict(n=len(picks),games=len(groups),hits=int(y[picks].sum()),hit_rate=float(y[picks].mean()),
                proper_score=metrics(pred[arm][picks],y[picks]),market_mix=dict(by_market),rank_hit_rate={str(k):float(np.mean(v)) for k,v in by_rank.items()})
    rank_ci={}
    if rank_scores:
        dates=sorted(set(v[1] for v in rank_blocks['V5'].values()))
        if len(dates)>=5:
            ix=np.random.default_rng(11).integers(len(dates),size=(2000,len(dates)))
            for arm in rank_scores:
                z=np.array([[sum(rank_blocks[arm][g][0]-rank_blocks['V5'][g][0] for g in groups if rank_blocks['V5'][g][1]==day),
                             4*sum(rank_blocks['V5'][g][1]==day for g in groups)] for day in dates])
                b=z[ix].sum(1);rank_ci[arm]=np.quantile(b[:,0]/b[:,1],[.025,.975]).tolist()
    # Fixed probability range: actual prop-reach probability, not favorite games.
    competitive=valid&(raw>=.5)&(raw<.8)
    return dict(all=report(valid),by_market={m:report(valid&(market==m)) for m in MARKETS},
                competitive_by_market={m:report(competitive&(market==m)) for m in MARKETS},
                fixed_top4_core_ranking=rank_scores,top4_hit_rate_delta_vs_V5_date_ci=rank_ci,availability=metrics(pa[np.isfinite(pa)],ay[np.isfinite(pa)]),all_positive_thresholds=len(rows),
                excluded=dict(excluded),unevaluated_pretraining=int((~valid).sum()),folds=folds,
                all_players_availability_n=len(av),capture_day_cutoff=True,certified_guard=True,prospective=False,promotion_eligible=False)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--archive',required=True);p.add_argument('--grades',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    r=run(a.archive,a.grades);Path(a.out).write_text(json.dumps(r,indent=2));print('NBA_FOUR_MARKET_AVAILABILITY',json.dumps({k:v for k,v in r.items() if k!='folds'},sort_keys=True))
