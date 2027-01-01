"""NHL team-moneyline research only. MoneyPuck.com public noncommercial data.
Compare earlier realized goals with earlier 5v5 xG + PP/PK channels.
Official NHL schedule finals answer the OT/SO winner question. No future goalie
identity, no use of the target game's xG, no comparison masquerading as SOG V2.
"""
import argparse,collections,concurrent.futures,datetime as dt,hashlib,json,math
from pathlib import Path
from urllib.request import urlopen,Request
import numpy as np,pandas as pd
from scipy.stats import skellam
from sklearn.linear_model import PoissonRegressor
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline

def source_finals(team):
    try:
        url=f'https://api-web.nhle.com/v1/club-schedule-season/{team}/20262027'
        with urlopen(Request(url,headers={'User-Agent':'PropEdge-Research'}),timeout=25) as f:raw=f.read()
        doc=json.loads(raw);rows={}
        for g in doc['games']:
            if g.get('gameState') not in ('FINAL','OFF') or g.get('gameType')!=2:continue
            h,a=g['homeTeam'],g['awayTeam']
            if h.get('score') is None or a.get('score') is None or h['score']==a['score']:continue
            rows[str(g['id'])]=(h['abbrev'],a['abbrev'],int(h['score']>a['score']),g.get('gameOutcome',{}).get('lastPeriodType'))
        return rows,hashlib.sha256(raw).hexdigest()
    except Exception as e:return {},type(e).__name__

def date(s):return dt.date.fromisoformat(s)
def week(s):return (date(s)-dt.timedelta(days=date(s).weekday())).isoformat()
def choose(cols,*options):
    for k in options:
        if k in cols:return k
    raise ValueError('missing source schema: '+repr(options))

def load(path):
    cols=pd.read_csv(path,nrows=0).columns
    team=choose(cols,'team','playerTeam','name');ice=choose(cols,'iceTime','icetime');adj=None
    for k in ('scoreVenueAdjustedxGoalsFor','scoreAdjustedxGoalsFor'):
        if k in cols and k.replace('For','Against') in cols:adj=k;break
    fields=['season','gameId','gameDate','situation','home_or_away','goalsFor','goalsAgainst','xGoalsFor','xGoalsAgainst',team,ice]
    if adj:fields+=[adj,adj.replace('For','Against')]
    shots=choose(cols,'shotsOnGoalFor','unblockedShotAttemptsFor','shotAttemptsFor')
    fields+=[shots,shots.replace('For','Against')]
    df=pd.read_csv(path,usecols=list(set(fields)),low_memory=False)
    df=df[df['season'].isin([2024,2025,2026])].copy()
    df['gid']=df.gameId.astype(str);df=df[df.gid.str[4:6]=='02']
    df['day']=pd.to_datetime(df.gameDate.astype(str),format='%Y%m%d',errors='coerce').dt.strftime('%Y-%m-%d')
    df=df[df.day.notna()]
    groups=collections.defaultdict(dict)
    for r in df.to_dict('records'):
        key=(r['gid'],str(r[team]));sit=str(r['situation'])
        if sit in groups[key]:raise ValueError('duplicate team situation')
        groups[key][sit]=r
    games=collections.defaultdict(dict);missing=0
    for (gid,t),rr in groups.items():
        if not all(k in rr for k in ('all','5on5','5on4','4on5')):missing+=1;continue
        a=rr['all'];ev=rr['5on5'];pp=rr['5on4'];pk=rr['4on5'];vals=[a['goalsFor'],a['goalsAgainst'],ev[adj or 'xGoalsFor'],ev[(adj or 'xGoalsFor').replace('For','Against')],pp['xGoalsFor'],pk['xGoalsAgainst'],ev[ice],pp[ice],pk[ice],ev['xGoalsFor'],ev['xGoalsAgainst'],ev[shots],ev[shots.replace('For','Against')],pp[shots],pk[shots.replace('For','Against')]]
        if not all(math.isfinite(float(v)) and float(v)>=0 for v in vals):missing+=1;continue
        # Prior-game xG contributions and exposure; actual final score only as label.
        games[gid][str(a['home_or_away']).upper()]=(str(t),a['day'],np.asarray(vals,float),int(a['season']))
    merged=[]
    for gid,rs in games.items():
        if set(rs)!={'HOME','AWAY'}:continue
        h,d,y,season=rs['HOME'];a,dd,z,_=rs['AWAY']
        if d!=dd or y[0]!=z[1] or y[1]!=z[0]:raise ValueError('team score mismatch')
        merged.append((d,gid,h,a,y,z,season))
    return sorted(merged),adj,missing,len(df)

def features(hist,t,cutoff):
    rr=[r for d,r in hist[t] if d<=cutoff][-15:]
    if len(rr)<6:return None
    x=np.array(rr);w=.90**np.arange(len(rr)-1,-1,-1)
    avg=(w@x)/w.sum()
    return np.r_[avg[:6],avg[2:4]*3600/np.maximum(avg[6],1),avg[4]*3600/max(avg[7],1),avg[5]*3600/max(avg[8],1),
                 avg[7:9]/60,avg[9:11],avg[9:11]*3600/max(avg[6],1),avg[11:13]*3600/max(avg[6],1),avg[13]*3600/max(avg[7],1),avg[14]*3600/max(avg[8],1)]

def run(path):
    games,adj,missing,rows=load(path);hist=collections.defaultdict(list);training=[];test=[]
    for d,gid,h,a,y,z,season in games:
        co=(date(d)-dt.timedelta(days=2)).isoformat();hh,aa=features(hist,h,co),features(hist,a,co)
        if hh is not None and aa is not None:
            X=np.array([[1,*hh[:12],*aa[:12],*hh[12:],*aa[12:]],[0,*aa[:12],*hh[:12],*aa[12:],*hh[12:]]]);r=(d,gid,h,a,X,[y[0],z[0]])
            training.append(r)
            if season==2026 and d>='2026-12-01':test.append(r)
        hist[h].append((d,y));hist[a].append((d,z))
    teams=sorted({r[2] for r in test}|{r[3] for r in test})
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:f=list(pool.map(source_finals,teams))
    finals={};hashes={}
    for t,(rr,sha) in zip(teams,f):
        hashes[t]=sha
        for gid,v in rr.items():
            if gid in finals and finals[gid]!=v:raise ValueError('official schedule disagreement')
            finals[gid]=v
    unpack=collections.defaultdict(list);ex=collections.Counter()
    for r in test:
        fin=finals.get(r[1])
        if fin is None:ex['no_official_final']+=1;continue
        if fin[:2]!=(r[2],r[3]):ex['team_crosswalk_mismatch']+=1;continue
        unpack[week(r[0])].append((r,fin[2],fin[3]))
    columns={'goals_only':[0,1,2,13,14],
             'five_on_five_xg':[0,1,2,3,4,7,8,13,14,15,16,19,20],
             'special_teams':list(range(25)),
             'raw_xg_special_teams':[k for k in range(25) if k not in (3,4,7,8,15,16,19,20)]+[25,26,27,28,33,34,35,36],
             'event_counts_no_xg':[0,1,2,11,12,13,14,23,24,29,30,31,32,37,38,39,40]}
    results=[];folds={}
    for w,rr in sorted(unpack.items()):
        co=(date(w)-dt.timedelta(days=2)).isoformat();tr=[r for r in training if r[0]<=co]
        if len(tr)<500:raise ValueError('training coverage')
        x=np.array([r[4] for r in tr]);y=np.array([r[5] for r in tr]);xx=np.array([r[0][4] for r in rr])
        pred={}
        for k,c in columns.items():
            model=make_pipeline(StandardScaler(),PoissonRegressor(alpha=.15,max_iter=1000)).fit(x[:,:,c].reshape(-1,len(c)),y.ravel())
            lam=model.predict(xx[:,:,c].reshape(-1,len(c))).reshape(-1,2).clip(.1,8)
            h,a=lam.T;p=skellam.sf(0,h,a)+.5*skellam.pmf(0,h,a)
            pred[k]=p
        folds[w]={'n':len(rr),'training':len(tr)}
        for i,(r,y,ot) in enumerate(rr):results.append(dict(date=r[0],y=y,period=ot,p={k:float(v[i]) for k,v in pred.items()}))
    if len(results)<100:return dict(status='insufficient official matched finals',source_rows=rows,eligible_targets=len(test),n=len(results),excluded=dict(ex),official_source_hashes=hashes,promotion_eligible=False)
    def score(rs):
        yy=np.array([r['y'] for r in rs]);ll={};out={};ds=np.array([r['date'] for r in rs])
        for k in columns:
            p=np.clip([r['p'][k] for r in rs],1e-7,1-1e-7);ll[k]=-yy*np.log(p)-(1-yy)*np.log1p(-p)
            out[k]={'ll':float(ll[k].mean()),'brier':float(np.mean((p-yy)**2)),'accuracy':float(np.mean((p>=.5)==yy))}
        d=sorted(set(ds));rng=np.random.default_rng(7);ci={}
        if len(d)>1:
            b=rng.integers(len(d),size=(2000,len(d)))
            for k in columns:
                if k=='goals_only':continue
                diff=ll[k]-ll['goals_only'];a=np.array([[sum(diff[ds==day]),sum(ds==day)] for day in d]);q=a[b].sum(1);ci[k]=np.quantile(q[:,0]/q[:,1],[.025,.975]).tolist()
        return dict(n=len(rs),dates=len(d),scores=out,delta_vs_goals_ll_cluster_ci=ci)
    comp=[r for r in results if .5<=max(r['p']['goals_only'],1-r['p']['goals_only'])<=.8]
    return dict(source_rows=rows,source_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(),games=len(games),missing_team_situations=missing,
                targets=len(test),excluded=dict(ex),five_on_five_feature=adj or 'raw xGoals (not score adjusted)',all=score(results),competitive=score(comp) if comp else None,folds=folds,
                prior_game_two_day_embargo=True,provider_xg_training_cutoff_unverified=True,actual_goalie_not_used=True,no_confirmed_goalie_source=True,ot_shootout_tie_split=.5,source='MoneyPuck.com; research only',official_source_hashes=hashes,market='team moneyline; not existing NHL SOG V2',promotion_eligible=False)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--csv',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    r=run(a.csv);Path(a.out).write_text(json.dumps(r,indent=2));print('NHL_INTENSITY',json.dumps({k:v for k,v in r.items() if k!='official_source_hashes'},sort_keys=True))
