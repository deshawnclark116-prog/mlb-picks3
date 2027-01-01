"""Coherent capped SOG distribution challenger using frozen first-seen odds.
No protected/live feed, no missing outcome zeros, no cross-horizon duplication
in training. Count support 0,1,2,3,4,5+; five nested thresholds per forecast.
"""
import argparse,collections,datetime as dt,hashlib,json,math
from pathlib import Path
import numpy as np
from scipy.optimize import minimize,brentq,minimize_scalar
from scipy.special import logsumexp
from scipy.stats import poisson,nbinom,rankdata

def roc_auc_score(y,p):
    n=int(sum(y));m=len(y)-n
    return (rankdata(p)[y].sum()-n*(n+1)/2)/(n*m)
UTC=dt.timezone.utc
def date(s):return dt.date.fromisoformat(s)
def utc(s):return dt.datetime.fromisoformat(s.replace('Z','+00:00')).astimezone(UTC)
K=np.arange(6);TH=np.arange(1,6)
def survival(p):return 1-np.cumsum(p,axis=-1)[...,:5]
def pmf(p):
    z=-np.diff(np.r_[1.,p,0.])
    if (z< -1e-7).any() or abs(z.sum()-1)>1e-7:raise ValueError('invalid frozen nested probability')
    return np.maximum(z,0)/np.maximum(z,0).sum()
def poisson_mean(p):
    target=sum(p)
    if not 0<target<5:return .001 if target<=0 else 20.
    return brentq(lambda mu:poisson.sf(TH-1,mu).sum()-target,.000001,100.)
def nb_prob(mu,shape):
    p=nbinom.pmf(np.arange(5),shape,shape/(shape+mu))
    return np.r_[p,max(0.,1-p.sum())]
def poisson_prob(mu):
    p=poisson.pmf(np.arange(5),mu);return np.r_[p,max(0.,1-p.sum())]
def nb_means(target,shape):
    target=np.asarray(target,float);lo=np.zeros_like(target)+1e-8;hi=np.zeros_like(target)+1000.
    for _ in range(30):
        mu=(lo+hi)/2
        mean=nbinom.sf(TH[None,:]-1,shape,(shape/(shape+mu))[:,None]).sum(1)
        lo=np.where(mean<target,mu,lo);hi=np.where(mean<target,hi,mu)
    return (lo+hi)/2
def nb_mean(target,shape):return float(nb_means([target],shape)[0])
def read(grade,original):
    doc=json.loads(Path(grade).read_text());receipts={}
    for p in sorted(Path(original).glob('*.json')):
        v=json.loads(p.read_text())
        for r in v.get('predictions',[]):
            key=(str(r['game_id']),str(r['player_id']),r['original_forecast_horizon'])
            if key in receipts:raise ValueError('duplicate original key')
            receipts[key]=r
    groups=collections.defaultdict(list)
    for r in doc['predicted_vs_actual']:groups[str(r['game_id']),str(r['player_id']),r['source_horizon']].append(r)
    rows=[];ex=collections.Counter()
    for (g,p,h),rs in groups.items():
        if len(rs)!=5 or {r['milestone_shots'] for r in rs}!=set(range(1,6)):raise ValueError('invalid threshold keys')
        if any(r['result'] not in ('HIT','MISS') for r in rs):ex['unverified']+=1;continue
        if (g,p,h) not in receipts:ex['missing_original_receipt']+=1;continue
        vals={r['actual_sog'] for r in rs}
        if len(vals)!=1 or not all(isinstance(v,(int,float)) and v>=0 and int(v)==v for v in vals):raise ValueError('final conflict')
        actual=int(vals.pop());probs=np.array([r['probability_pre_tip'] for r in sorted(rs,key=lambda r:r['milestone_shots'])],float)
        if not np.isfinite(probs).all() or (probs<0).any() or (probs>1).any():raise ValueError('bad probability')
        for r in rs:
            if (actual>=r['milestone_shots'])!=(r['result']=='HIT'):raise ValueError('grade mismatch')
        src=receipts[g,p,h];tip=utc(src['scheduled_start']);generated=utc(src['original_source_generated_at'])
        cutoff=utc(src['original_source_cutoff_at']);captured=utc(src['captured_at_utc'])
        if not generated<=cutoff<tip or not captured<tip or generated>captured:ex['original_time_conflict']+=1;continue
        orig=np.array([src['original_model_p_ge'][str(k)] for k in TH],float)
        if not np.allclose(probs,orig,rtol=0,atol=1e-9):raise ValueError('frozen probability mismatch')
        # Use actual exact source generation, not scheduled horizon label. The
        # two-day calendar embargo is conservative but not proof of publication.
        cut=(min(generated,captured)-dt.timedelta(days=2)).date()
        rows.append(dict(g=g,p=p,h=h,day=tip.date(),cut=cut,actual=actual,cap=min(5,actual),pmf=pmf(probs),surv=probs,base_mean=sum(probs)))
    if len(groups)!=len(rows)+sum(ex.values()):raise ValueError('row conservation')
    seen={}
    for r in rows:
        key=(r['g'],r['p'])
        if key in seen and seen[key]!=r['actual']:raise ValueError('cross horizon outcome mismatch')
        seen[key]=r['actual']
    return rows,ex,len(groups)
def tilt(base,feat,params):
    # Mass is preserved even after regularized mean/shape adjustment.
    # Small epsilon handles finite archived precision at impossible bins.
    x=(K-2.)/2.;shape=x*x
    z=np.log(np.maximum(base,1e-8))+params[0]*x+params[1]*shape
    if len(params)>2:z=z+params[2]*feat[0]*x+params[3]*feat[1]*x
    return np.exp(z-logsumexp(z))
def train_tilt(rr,with_history):
    base=np.array([r['pmf'] for r in rr]);targets=np.array([r['cap'] for r in rr]);f=np.array([r['feat'] for r in rr])
    x=(K-2.)/2.;z0=np.log(np.maximum(base,1e-8))
    def obj(b):
        z=z0+b[0]*x+b[1]*x*x
        if with_history:z=z+b[2]*f[:,0,None]*x+b[3]*f[:,1,None]*x
        return float(np.mean(logsumexp(z,axis=1)-z[np.arange(len(rr)),targets])+.05*np.sum(b*b))
    v=minimize(obj,np.zeros(4 if with_history else 2),method='L-BFGS-B',bounds=[(-1.5,1.5)]*(4 if with_history else 2))
    if not v.success:raise ValueError('tilt fit failed')
    return v.x
def evaluate(rs):
    names=list(rs[0]['arms']);out={};losses={};briers={};rungs={}
    actual=np.array([r['cap'] for r in rs]);yy=actual[:,None]>=TH[None,:];d=np.array([r['day'].isoformat() for r in rs])
    for k in names:
        dist=np.array([r['arms'][k] for r in rs]);p=np.clip(survival(dist),1e-7,1-1e-7)
        loss=-yy.astype(float)*np.log(p)-(~yy).astype(float)*np.log1p(-p)
        losses[k]=loss.mean(1);briers[k]=((p-yy)**2).mean(1);rungs[k]=loss
        out[k]=dict(milestone_LL=float(losses[k].mean()),milestone_Brier=float(briers[k].mean()),
            capped_count_LL=float(-np.log(np.maximum(dist[np.arange(len(rs)),actual],1e-8)).mean()),
            capped_count_CRPS=float(((p-yy)**2).sum(1).mean()),
            milestone_observed=yy.mean(0).tolist(),milestone_pred=p.mean(0).tolist())
    u=sorted(set(d));ci={}
    if len(u)>=5:
        ix=np.random.default_rng(17).integers(len(u),size=(2000,len(u)))
        for k in names:
            v=losses[k]-losses['V2'];a=np.array([[v[d==z].sum(),sum(d==z)] for z in u]);b=a[ix].sum(1);ci[k]=np.quantile(b[:,0]/b[:,1],[.025,.975]).tolist()
    per_line={}
    for j,th in enumerate(TH):
        obs=yy[:,j];q={}
        for k in names:
            p=np.clip(survival(np.array([r['arms'][k] for r in rs]))[:,j],1e-7,1-1e-7)
            z=rungs[k][:,j]-rungs['V2'][:,j];interval=None
            if len(u)>=5:
                a=np.array([[z[d==day].sum(),sum(d==day)] for day in u]);b=a[ix].sum(1);interval=np.quantile(b[:,0]/b[:,1],[.025,.975]).tolist()
            q[k]=dict(ll=float(rungs[k][:,j].mean()),brier=float(((p-obs)**2).mean()),mean_p=float(p.mean()),auc=float(roc_auc_score(obs,p)) if len(set(obs))>1 else None,delta_vs_V2_date_ci=interval)
        per_line[str(th-.5)]=dict(n=len(rs),observed=float(obs.mean()),scores=q)
    # Separate exact baseline-referenced 2.5/3.5 line and probability band
    # without treating thresholds from the same player-game as independent.
    raw=np.array([r['surv'] for r in rs]);mask=(raw>=.5)&(raw<=.8);competitive={}
    for j in (2,3):
        m=mask[:,j];competitive[str(TH[j]-.5)]={'n':int(m.sum()),'observed':float(yy[m,j].mean()) if m.any() else None,'ll':{k:float(rungs[k][m,j].mean()) for k in names} if m.any() else {}}
    return dict(n=len(rs),games=len({r['g'] for r in rs}),dates=len(u),scores=out,milestone_ll_delta_vs_V2_date_cluster_ci=ci,by_exact_line=per_line,competitive_2_5_3_5=competitive)
def run(grade,original):
    rows,ex,ng=read(grade,original)
    # Use one observation per player-game for historical targets. Earlier T24
    # records are primary. Never let the same game train through another horizon.
    train_src=[r for r in rows if r['h']=='T24H']
    hist=collections.defaultdict(list);past=sorted(train_src,key=lambda r:(r['day'],r['g'],r['p']));idx=0
    for r in sorted(rows,key=lambda r:(r['cut'],r['g'],r['p'],r['h'])):
        while idx<len(past) and past[idx]['day']<=r['cut']:
            z=past[idx];idx+=1;hist[z['p']].append(z)
        h=hist[r['p']][-10:];w=.87**np.arange(len(h)-1,-1,-1)
        # Recent capped shot residual and form-versus-current expectation.
        residual=sum(wi*(z['cap']-z['base_mean']) for wi,z in zip(w,h))/(sum(w)+4.)
        form=(sum(wi*z['cap'] for wi,z in zip(w,h))-sum(w)*r['base_mean'])/(sum(w)+4.)
        r['feat']=[float(np.clip(residual,-2,2)),float(np.clip(form,-2,2))]
    results=[];folds={}
    for d in sorted({r['day'] for r in rows}):
        rr=[r for r in rows if r['day']==d];cut=min(r['cut'] for r in rr)
        tr=[r for r in train_src if r['day']<=cut]
        if len(tr)<300:continue
        b0=train_tilt(tr,False);b1=train_tilt(tr,True)
        # Refit dispersion on earlier categorical counts, not five independent
        # Bernoulli observations. Match original capped expected counts.
        target=np.array([r['base_mean'] for r in tr]);labels=np.array([r['cap'] for r in tr])
        def objective(logshape):
            shape=np.exp(logshape);mu=nb_means(target,shape);p=shape/(shape+mu)
            q=np.where(labels==5,nbinom.sf(4,shape,p),nbinom.pmf(labels,shape,p))
            return float(-np.log(np.maximum(q,1e-8)).mean())
        shape=float(np.exp(minimize_scalar(objective,bounds=(math.log(.5),math.log(80)),method='bounded',options={'maxiter':18}).x))
        means=nb_means([r['base_mean'] for r in rr],shape)
        for r,nb_mu in zip(rr,means):
            r['arms']={'V2':r['pmf'],'mean_matched_poisson':poisson_prob(poisson_mean(r['surv'])),
                'mean_matched_NB':nb_prob(nb_mu,shape),
                'shape_tilt':tilt(r['pmf'],r['feat'],b0),'shape_history_tilt':tilt(r['pmf'],r['feat'],b1)}
            results.append(r)
        folds[d.isoformat()]=dict(n=len(rr),train=len(tr),shape=shape)
    return dict(original_clusters=ng,verified=len(rows),excluded=dict(ex),unscored_warmup=len(rows)-len(results),
        by_horizon={h:evaluate([r for r in results if r['h']==h]) for h in sorted({r['h'] for r in results})},
        training_horizon='T24H',exact_frozen_source_generation_cutoff=True,whole_game_date_cluster=True,count_tail='5_plus',folds=folds,prospective=False,promotion_eligible=False)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--grade',required=True);p.add_argument('--originals',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    r=run(a.grade,a.originals);Path(a.out).write_text(json.dumps(r,indent=2));print('NHL_SOG_COUNT',json.dumps({k:v for k,v in r.items() if k!='folds'},sort_keys=True))
