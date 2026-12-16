"""Frozen December 15 ranking challenger, research-only prospective ledger.
Run from pinned training checkout, live data and ledger paths are absolute.
Never overwrite first-seen cards or use current-date outcomes as features.
"""
import sys,json,math,random
from pathlib import Path
from datetime import datetime
from collections import defaultdict,Counter
from statistics import mean
sys.path.insert(0,'nba')
from nba_v5_exact_card_audit import select,load_archive,date_et,paired_metrics
archive=Path('docs/nba_v5_archive/last');grade=Path('docs/nba_v5_grades/last')
cards=[];seen=set();skip=Counter();all_finals=defaultdict(list);cohort={};options=defaultdict(list)
# Last original archive remains the priority. Other snapshots only
# contribute a game if its original last archive cannot supply a card.
for directory,kind,priority in [('nba_v5','last',0),('nba_v5','first',2),('nba_v5_lineup','last',1),('nba_v5_lineup','first',3)]:
    archive=Path('docs/'+directory+'_archive')/kind;grade=Path('docs/'+directory+'_grades')/kind
    for fp in sorted(list(archive.glob('*.json'))+list(archive.glob('*.json.gz'))):
        for g in load_archive(fp).get('games',[]):
            gid=str(g['game_id']);gp=grade/(gid+'.json')
            if not gp.exists():skip['missing_grade_snapshot']+=1;continue
            ts=g.get('forecast_at_utc');tip=g.get('tipoff_utc')
            if not ts or not tip or datetime.fromisoformat(ts.replace('Z','+00:00'))>=datetime.fromisoformat(tip.replace('Z','+00:00')):skip['invalid_time']+=1;continue
            gr=json.loads(gp.read_text())
            if str(gr['game_id'])!=gid or gr.get('forecast_at_utc')!=ts:skip['mismatch']+=1;continue
            day=date_et(tip)
            if gid not in seen and priority==0:
                for a in gr.get('rows',[]):
                    if a.get('played') and isinstance(a.get('actual'),(int,float)) and isinstance(a.get('minutes_actual'),(int,float)):
                        all_finals[day].append((str(a['player_id']),a['market'],a['actual'],a['minutes_actual'],gid))
                seen.add(gid)
            # Exact same selection rules, except expected starters in explicitly separate sensitivity cohort.
            for label,allowed in [('confirmed',{'CONFIRMED_STARTER'}),('expected',{'CONFIRMED_STARTER','EXPECTED_STARTER'})]:
                gg={**g,'rows':[r for r in g['rows'] if r.get('starter_evidence') in allowed]}
                rows=select(gg,gr.get('rows',[]),require_confirmed=False)
                rows=[r for r in rows if r['probability_contract']=='DNP_INCLUSIVE' and r['market'] in {'points','rebounds','assists','three_pointers_made'}]
                if len(rows)<10:continue
                raw={(str(r['player_id']),r['market']):r for r in g['rows']}
                finals={(str(r['player_id']),r['market']):r for r in gr['rows']}
                for r in rows:
                    k=(r['player_id'],r['market']);a=raw[k];bb=finals[k]
                    assert abs(a['mean']-bb['projection'])<.001
                    r['mean']=a['mean'];r['actual']=bb.get('actual');r['played']=bool(bb.get('played'))
                    r['role']=(a.get('archetype') or {}).get('role_class','UNKNOWN')
                    r['opp']=(a.get('archetype') or {}).get('opportunity_features') or {}
                    u=a.get('uncertainty_audit') or {}
                    r['sd']=u.get('simulation_sd');r['minutes_low']=u.get('minutes_p10');r['minutes_high']=u.get('minutes_p90')
                    r['date']=day;r['game']=gid
                options[gid].append((label!='confirmed',priority,day,rows))
for gid,opts in options.items():
    expected,priority,day,rows=min(opts,key=lambda v:(v[0],v[1]))
    cohort[gid]='original_confirmed' if not expected and priority==0 else 'extra_confirmed' if not expected else 'extra_expected'
    cards.append((gid,day,rows))
print('EXPANDED_COVERAGE '+json.dumps({'unique_games':len(cards),'cohort':dict(Counter(cohort.values())),'by_date':dict(Counter(d for g,d,r in cards)),'skips':dict(skip)}),flush=True)
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.impute import SimpleImputer
from datetime import date
use={'points','rebounds','assists','three_pointers_made'}
focus={'rebounds','assists','three_pointers_made'}
cards=[(g,d,[r for r in rs if r['market'] in use]) for g,d,rs in cards]
cards=[c for c in cards if len(c[2])>=4]
def groups(rs,fn):
    z=defaultdict(list)
    for r in rs:z[fn(r)].append(r)
    return {str(k):paired_metrics(v) for k,v in sorted(z.items(),key=lambda t:str(t[0]))}
bands=lambda r:f"{int(r['p']*20)*5:02d}-{int(r['p']*20)*5+5:02d}"
allrows=[r for g,d,rs in cards for r in rs]
selected=[r for g,d,rs in cards for r in rs[:4]]
omitted=[r for g,d,rs in cards for r in rs[4:]]
diagnostics={'all':groups(allrows,lambda r:r['market']),'selected':groups(selected,lambda r:r['market']),'outside_top4':groups(omitted,lambda r:r['market']),'market_band':groups(allrows,lambda r:r['market']+':'+bands(r)),'outside_band':groups(omitted,lambda r:r['market']+':'+bands(r)),'selected_band':groups(selected,lambda r:r['market']+':'+bands(r))}
print('MARKET_DIAGNOSTICS '+json.dumps(diagnostics),flush=True)
from sklearn.metrics import log_loss
from scipy.special import expit,logit
# Predeclared universe: original top ten, then rank the same targets.
# Points can remain eligible, no steals or blocks; never substitute easier targets.
# Train only on prior-date top-ten cards. Actuals enter history after full ET day.
days=defaultdict(list)
for gid,day,rs in cards:
    if len(rs)>=10:days[day].append((gid,rs[:10]))
dates=sorted(days);cutoff=dates[len(dates)//2]
history=defaultdict(list);train=[];oof=[];results=defaultdict(list)
markets=sorted(use)
def num(x):return float(x) if isinstance(x,(int,float)) and math.isfinite(x) else np.nan
def history_features(r,day):
    h=history[(r['player_id'],r['market'])]
    t=r['target'];out=[]
    for span in [5,15,40]:
        z=h[-span:]
        if not z:out.extend([0,.5,0,0,0]);continue
        v=np.array([a[0] for a in z]);mn=np.array([a[1] for a in z])
        w=np.exp(-abs(mn-r['minutes_forecast'])/10) if r['minutes_forecast'] is not None else np.ones(len(v))
        out.extend([len(v),(sum(w*(v>=t))+2)/(sum(w)+4),float(np.mean(v)-t),float(np.std(v)),float(np.mean(mn))])
    return out
def features(r,day):
    m=r['market'];t=r['target'];op=r['opp'];p=float(r['p']);minutes=num(r['minutes_forecast'])
    k={'three_pointers_made':'three_attempts_per36','assists':'assists_per36','rebounds':'rebounds_per36','points':'fga_per36'}[m]
    exposure=num(op.get(k))*minutes/36
    b=np.array([logit(np.clip(p,.01,.99)),math.log1p(t),r['mean']-t,minutes,num(r['sd']),exposure/max(t,1),num(r['minutes_high'])-num(r['minutes_low']),r['p_active']])
    return np.r_[b,[int(m==k) for k in markets],*[b*int(m==k) for k in markets],history_features(r,day)]
def prepare(rs,day):
    X=np.stack([features(r,day) for r in rs]);y=np.array([r['y'] for r in rs])
    return X,y
# New independent engine: reconstruct empirical player stat survival
# from actual full-season box scores, not the small V5 grading pool.
# Use strictly earlier calendar days than the archived forecast itself.
from nba_v4_backtest import load
from scipy.stats import betabinom
raw=load([Path('nba/data/nba_v4_games_2025_26.jsonl.gz'),Path('nba/data/nba_v4_games_2026_27.jsonl')])
from bisect import bisect_left
stat={'points':'pts','rebounds':'reb','assists':'ast','three_pointers_made':'tpm'}
rawhist=defaultdict(list)
for game in raw:
    dt=date_et(game['date']) if 'T' in game['date'] else game['date'][:10]
    for p in game['players']:
        if p['min']>0:rawhist[str(p['id'])].append((dt,p))
for h in rawhist.values():h.sort(key=lambda x:x[0])
print('RAW_COVERAGE '+json.dumps({'games':len(raw),'players':len(rawhist),'first':raw[0]['date'],'last':raw[-1]['date']}),flush=True)
# Archive capture dates, never use a game played after capture.
capture={}
for fp in sorted(list(Path('docs/nba_v5_archive/last').glob('*.json'))+list(Path('docs/nba_v5_archive/last').glob('*.json.gz'))):
    for g in load_archive(fp).get('games',[]):
        capture[str(g['game_id'])]=date_et(g['forecast_at_utc'])
def raw_score(r,asof):
    entries=[(d,p) for d,p in rawhist[r['player_id']] if d<asof][-60:]
    if not entries or len(entries)<5:return None
    m=r['market'];t=r['target'];mins=r['minutes_forecast']
    if not isinstance(mins,(int,float)) or mins<=0:return None
    # Recency weighting across the offseason, soft role/minutes matching.
    lag=np.array([(date.fromisoformat(asof)-date.fromisoformat(d)).days for d,p in entries])
    mm=np.array([p['min'] for d,p in entries],float)
    w=np.exp(-lag/90.)*np.exp(-abs(mm-mins)/9.)*np.array([1. if p.get('start') else .35 for d,p in entries])
    if not w.sum()>0:return None
    neff=float(w.sum()**2/(w@w))
    if neff<3:return None
    vals=np.array([p[stat[m]] for d,p in entries],float)
    # Direct empirical survival at the exact target, Jeffreys prior.
    # Scale weights to effective sample size to reflect dependence
    # on a small number of comparable games.
    survival=(float(np.dot(w,vals>=t))/w.sum()*neff+.5)/(neff+1.)
    # Three-point mechanism separates shot opportunities and shooting
    # conversion. Integrate beta-binomial uncertainty across actual
    # comparable attempt volumes; use a broad prior, not V5 mean.
    mechanism=survival
    if m=='three_pointers_made':
        att=np.array([p['tpa'] for d,p in entries],int)
        if np.any(vals>att):raise ValueError('made threes exceed attempts')
        ws=w/w.max()
        alpha=3.+float(np.dot(ws,vals));beta=5.+float(np.dot(ws,att-vals))
        q=betabinom.sf(t-1,att,alpha,beta)
        mechanism=float(np.dot(w,q)/w.sum())
    # Playing probability is the only original model input to the
    # standalone raw survivor, apart from projected minutes/target.
    return survival*r['p_active'],mechanism*r['p_active'],neff

import argparse,hashlib
from datetime import timezone
from nba_v5_exact_card_audit import whole,reach,MARKET_ORDER
args=argparse.ArgumentParser()
args.add_argument('--live',required=True,type=Path)
args.add_argument('--ledger',required=True,type=Path)
args=args.parse_args()
live=args.live.resolve();ledger=args.ledger.resolve()
(ledger/'originals').mkdir(parents=True,exist_ok=True)
(ledger/'grades').mkdir(parents=True,exist_ok=True)
# Fit once using pinned original archive; maintain the exact research feature recipe.
trained_days=set()
for day in sorted(set(days)|set(all_finals)):
    for gid,rs in days[day]:
        if cohort[gid]=='original_confirmed':
            X,y=prepare(rs,day);train.append((day,X,y));trained_days.add(day)
    seen_final=set()
    for pid,m,a,mn,gid in all_finals[day]:
        k=(pid,m,gid)
        if k in seen_final:continue
        seen_final.add(k);history[(pid,m)].append((a,mn))
assert len(train)==130, len(train)
xx=np.concatenate([t[1] for t in train]);yy=np.concatenate([t[2] for t in train])
prep=make_pipeline(SimpleImputer(strategy='median',keep_empty_features=True),StandardScaler()).fit(xx)
model=LogisticRegression(C=.05,max_iter=500).fit(prep.transform(xx),yy)
training_end=max(trained_days)
# Frozen coefficients; update only raw pregame histories from the current source.
raw=load([live/'nba/data/nba_v4_games_2025_26.jsonl.gz',live/'nba/data/nba_v4_games_2026_27.jsonl'])
rawhist.clear()
raw_dates={}
for game in raw:
    dt=date_et(game['date']) if 'T' in game['date'] else game['date'][:10]
    raw_dates[str(game['game_id'])]=dt
    for p in game['players']:
        if p['min']>0:rawhist[str(p['id'])].append((dt,p))
for h in rawhist.values():h.sort(key=lambda x:x[0])
now=datetime.now(timezone.utc)
def stamp(s):return datetime.fromisoformat(s.replace('Z','+00:00'))
def live_card(g):
    z=[];seen=set()
    for a in g.get('rows',[]):
        m=a.get('market')
        if m not in use or a.get('starter_evidence')!='CONFIRMED_STARTER' or a.get('reported_status')=='OUT' or not float(a.get('p_active') or 0)>=.75:continue
        v=a.get('mean')
        if not isinstance(v,(int,float)) or not math.isfinite(v) or v<0:continue
        t=whole(v)
        if t<{'points':6,'rebounds':3,'assists':2,'three_pointers_made':1}[m] or reach(a,t) is None:continue
        q=a.get('reach_probabilities') or {};p=q.get('probability_including_dnp')
        if q.get('whole_projection')!=t or not isinstance(p,(float,int)) or not 0<=p<=1:continue
        pid=str(a['player_id']);k=(pid,m)
        if k in seen:raise ValueError('duplicate live player market')
        seen.add(k);u=a.get('uncertainty_audit') or {}
        z.append({'player_id':pid,'player':a['player'],'market':m,'target':t,'p':p,'p_active':a['p_active'],'mean':v,
          'minutes_forecast':a.get('minutes_mean'),'opp':(a.get('archetype') or {}).get('opportunity_features') or {},
          'sd':u.get('simulation_sd'),'minutes_low':u.get('minutes_p10'),'minutes_high':u.get('minutes_p90')})
    return sorted(z,key=lambda r:(-r['p'],-r['p_active'],r['player'],MARKET_ORDER.index(r['market'])))[:10]
# Append only newly completed earlier-date grade history, not evaluation-day data.
for fp in sorted((live/'docs/nba_v5_grades/last').glob('*.json'),key=lambda f:raw_dates.get(f.stem,'9999-99-99')):
    d=json.loads(fp.read_text());ts=d.get('forecast_at_utc')
    if not ts:continue
    # Raw final game dates are authoritative for the history cutoff.
    gid=str(d.get('game_id'))
    # A final can only enter history when its known game date is prior to today.
    game_day=raw_dates.get(gid)
    if game_day is None:continue
    if game_day<=training_end or game_day>=date_et(now.isoformat()):continue
    for a in d.get('rows',[]):
        if a.get('played') and isinstance(a.get('actual'),(int,float)) and isinstance(a.get('minutes_actual'),(int,float)):
            history[(str(a['player_id']),a['market'])].append((a['actual'],a['minutes_actual']))
boardpath=live/'docs/nba_v5_latest/latest.json'
board=json.loads(boardpath.read_text())
captured=0;skipped=Counter()
for g in board.get('games',[]):
    gid=str(g['game_id']);f=ledger/'originals'/(gid+'.json')
    if f.exists():skipped['already_frozen']+=1;continue
    tip=stamp(g['tipoff_utc']);at=stamp(g['forecast_at_utc'])
    if not at<=now<tip or (tip-now).total_seconds()>5400 or date_et(at.isoformat())!=date_et(tip.isoformat()):
        skipped['not_current_neartip']+=1;continue
    if date_et(tip.isoformat())<=training_end:continue
    rs=live_card(g)
    if len(rs)!=10:skipped['no_complete_confirmed_card']+=1;continue
    X=np.stack([features(r,date_et(at.isoformat())) for r in rs]);dp=model.predict_proba(prep.transform(X))[:,1]
    p=np.array([r['p'] for r in rs]);mech=[];coverage=0
    for r in rs:
        z=raw_score(r,date_et(at.isoformat()))
        mech.append(r['p'] if z is None else z[1]);coverage+=z is not None
    mech=np.array(mech)
    probs={'original':p,'raw_v5_pool':(p+mech)/2,'raw_direct_pool':(dp+mech)/2}
    modes={}
    for name,q in probs.items():
        picks=[{'player_id':r['player_id'],'player':r['player'],'market':r['market'],'target':r['target'],'p':float(v)} for r,v in zip(rs,q)]
        modes[name]=sorted(picks,key=lambda r:-r['p'])
    receipt={'schema':'NBA_RANK_SHADOW_FROZEN_20261215_V1','game_id':gid,'tipoff_utc':g['tipoff_utc'],'source_forecast_at_utc':g['forecast_at_utc'],'captured_at_utc':now.isoformat(),'training_end':training_end,'training_games':len(train),'source_sha256':hashlib.sha256(boardpath.read_bytes()).hexdigest(),'raw_coverage':coverage,'models':modes,'research_only':True}
    if datetime.now(timezone.utc)>=tip:skipped['tip_passed_before_write']+=1;continue
    with f.open('x') as out:json.dump(receipt,out,indent=2)
    captured+=1
# Grade immutable candidates from independently saved final grade files.
for f in sorted((ledger/'originals').glob('*.json')):
    g=json.loads(f.read_text());gid=g['game_id'];target=ledger/'grades'/(gid+'.json')
    if target.exists():continue
    gp=live/'docs/nba_v5_grades/last'/(gid+'.json')
    if not gp.exists():continue
    d=json.loads(gp.read_text())
    if str(d.get('game_id'))!=gid:raise ValueError('wrong game grade')
    if stamp(g['tipoff_utc'])>=now:continue
    actual={(str(a['player_id']),a['market']):a for a in d.get('rows',[])}
    graded={};missing=False
    for mode,rows in g['models'].items():
        result=[]
        for r in rows:
            a=actual.get((r['player_id'],r['market']))
            if a is None or not isinstance(a.get('played'),bool) or (a['played'] and not isinstance(a.get('actual'),(int,float))):
                missing=True;break
            result.append({**r,'y':int(a['played'] and a['actual']>=r['target'])})
        graded[mode]=result
    if missing:continue
    with target.open('x') as out:json.dump({'game_id':gid,'day':date_et(g['tipoff_utc']),'models':graded,'original_sha256':hashlib.sha256(f.read_bytes()).hexdigest()},out,indent=2)
gs=[json.loads(f.read_text()) for f in sorted((ledger/'grades').glob('*.json'))]
def concord(rows):
    n=good=0.
    for i,a in enumerate(rows):
        for b in rows[i+1:]:
            if a['y']==b['y']:continue
            n+=1;good+=.5 if a['p']==b['p'] else int(a['y']>b['y'])
    return good,n
summary={'schema':'NBA_RANK_SHADOW_V1','captured_total':len(list((ledger/'originals').glob('*.json'))),'graded_games':len(gs),'new_captures':captured,'skipped':dict(skipped),'promotion_allowed':False,'models':{}}
for name in ['original','raw_v5_pool','raw_direct_pool']:
    rows=[r for g in gs for r in g['models'][name][:4]]
    c=[concord(g['models'][name]) for g in gs];n=sum(x[1] for x in c)
    c4=[concord(g['models'][name][:4]) for g in gs];n4=sum(x[1] for x in c4)
    summary['models'][name]={'top10_concordance':sum(x[0] for x in c)/n if n else None,'top4_concordance':sum(x[0] for x in c4)/n4 if n4 else None,'top4':paired_metrics(rows),'ranks':{str(i+1):paired_metrics([g['models'][name][i] for g in gs]) for i in range(10)},'perfect_cards':sum(all(r['y'] for r in g['models'][name][:4]) for g in gs)}
(ledger/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
print('PROSPECTIVE_RANK_SHADOW '+json.dumps(summary),flush=True)
