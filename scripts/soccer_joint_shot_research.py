"""Soccer joint score likelihood on causal goal + shot histories.
Open-matchday aggregate data, NOT game-state npxG or confirmed XI.
Top-five league predefined research slice; no odds or production writes.
"""
import argparse,collections,csv,datetime as dt,hashlib,io,json,math
from pathlib import Path
from urllib.request import urlopen,Request
import numpy as np
from scipy.optimize import minimize
from scipy.special import gammaln
from scipy.stats import poisson
TOP={"ENG_1_premier-league","ESP_1_la-liga","GER_1_bundesliga","ITA_1_serie-a","FRA_1_ligue-1"}
START="2026-12-01"

def num(x):
    try:
        v=float(x);return v if math.isfinite(v) and v>=0 else None
    except (TypeError,ValueError):return None
def date(x):return dt.date.fromisoformat(x)
def asof(d):return (date(d)-dt.timedelta(days=2)).isoformat()
def design(hist,home,away,d):
    def profile(t):
        prior=[r for r in hist[t] if r[0]<=asof(d)]
        valid=[r for r in prior if r[5] is not None and r[6] is not None and r[7] is not None and r[8] is not None and r[9]][-10:]
        if len(valid)<4:return None
        a=np.array([r[1:9] for r in valid]);w=.88**np.arange(len(a)-1,-1,-1)
        v=(w@a+3*np.array([1.4,1.4,0,0,4.5,4.5,12,12]))/(w.sum()+3)
        return [v[0],v[1],v[4],v[5],v[6],v[7],min(21,(date(d)-date(prior[-1][0])).days)]
    h,a=profile(home),profile(away)
    if h is None or a is None:return None
    # role-symmetric features, one side indicator; no incumbent xG.
    return np.array([[1,*h,*a],[0,*a,*h]])
def tau(h,a,gh,ga,r):
    return np.select([(gh==0)&(ga==0),(gh==0)&(ga==1),(gh==1)&(ga==0),(gh==1)&(ga==1)],
                     [1-h*a*r,1+h*r,1+a*r,1-r],default=1.)
def fit(x,y,joint):
    center=x.reshape(-1,x.shape[-1]).mean(0);scale=x.reshape(-1,x.shape[-1]).std(0).clip(.1)
    z=(x-center)/scale;z=np.concatenate([np.ones((*z.shape[:2],1)),z],axis=-1)
    def obj(b):
        lam=np.exp(np.clip(z@b[:-1],math.log(.15),math.log(5.)))
        r=b[-1];t=tau(lam[:,0],lam[:,1],y[:,0],y[:,1],r)
        return float(np.mean(np.sum(lam-y*np.log(lam)+gammaln(y+1),axis=1)-np.log(t))+.025*np.sum(b[1:-1]**2))
    b=np.zeros(z.shape[-1]+1);b[0]=math.log(1.4)
    opt=minimize(obj,b,method="L-BFGS-B",bounds=[(-2,2)]*(len(b)-1)+[(-.035,.035) if joint else (0,0)],options={"maxiter":200})
    if not opt.success:raise ValueError(opt.message)
    return center,scale,opt.x
def forecast(x,fit):
    c,s,b=fit;z=np.c_[np.ones(2),(x-c)/s];h,a=np.exp(np.clip(z@b[:-1],math.log(.15),math.log(5.)))
    k=np.arange(31);m=poisson.pmf(k,h)[:,None]*poisson.pmf(k,a)[None,:]
    m[:2,:2]*=np.array([[1-h*a*b[-1],1+h*b[-1]],[1+a*b[-1],1-b[-1]]])
    return np.array([np.tril(m,-1).sum(),np.trace(m),np.triu(m,1).sum()])/m.sum()
def run(root):
    root=Path(root);board=json.loads((root/"board.json").read_text())
    sources={r["competition"]:r["resultsUrl"] for r in board["source_receipts"]}
    selected={k:v for k,v in sources.items() if any("/"+t+"/" in v for t in TOP)}
    coverage={};train=[];targets=[];excluded=collections.Counter()
    grades={p.stem:json.loads(p.read_text()) for p in (root/"grades").glob("*.json")}
    queries=collections.defaultdict(list)
    for p in (root/"originals").glob("*.json"):
        g=grades.get(p.stem)
        if g is None:continue
        o=json.loads(p.read_text());f=o["forecast"];d=o["captured_at_utc"][:10]
        if f["league"] not in selected or d<START:continue
        if d>=f["date"] or g["original_captured_at_utc"]!=o["captured_at_utc"]:excluded["identity_time"]+=1;continue
        queries[f["league"]].append((o,g))
    for l,url in selected.items():
        if not url.startswith("https://raw.githubusercontent.com/oladeeayo/open-matchday/master/data/"):raise ValueError("source")
        with urlopen(Request(url,headers={"User-Agent":"propedge-research"}),timeout=45) as f:raw=f.read(2000000)
        rs=list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
        cv=collections.Counter();hist=collections.defaultdict(list);lookup={}
        for r in sorted(rs,key=lambda x:x["date"]):
            h,a=r["home"],r["away"];d=r["date"];y=[num(r["ft_home"]),num(r["ft_away"])]
            if None in y:continue
            cv["results"]+=1
            xg=[num(r.get(s+"_xg")) for s in ("home","away")];cv["both_xg"]+=int(None not in xg)
            sot=[num(r.get(s+"_target")) for s in ("home","away")];shots=[num(r.get(s+"_shots")) for s in ("home","away")]
            red=[num(r.get(s+"_red")) for s in ("home","away")]
            valid=red==[0.,0.] and None not in sot+shots
            cv["both_shots_known_no_red"]+=int(valid)
            if d<START:
                x=design(hist,h,a,d)
                if x is not None:train.append((x,y))
            k=(d,h,a)
            if k in lookup:raise ValueError("duplicate source match")
            lookup[k]=y
            for i,(t,opp) in enumerate(((h,a),(a,h))):
                j=1-i;hist[t].append((d,y[i],y[j],0,0,sot[i],sot[j],shots[i],shots[j],valid))
        coverage[l]={"counts":dict(cv),"sha256":hashlib.sha256(raw).hexdigest()}
        for o,g in queries[l]:
            f=o["forecast"];k=(f["date"],f["home"],f["away"]);y=[g["final_home_goals"],g["final_away_goals"]]
            if lookup.get(k)!=y:excluded["final_mismatch"]+=1;continue
            x=design(hist,f["home"],f["away"],o["captured_at_utc"][:10])
            if x is None:excluded["insufficient_causal_shot_history"]+=1;continue
            targets.append((x,y,[f["probabilities"][s] for s in ("home","draw","away")],f["date"],l))
    if len(train)<100 or not targets:raise ValueError("insufficient training or evaluation")
    x,y=map(np.array,zip(*train));models={k:fit(x,y,j) for k,j in (("independent",False),("joint_dc",True))}
    y=np.array([0 if a>b else 1 if a==b else 2 for _,(a,b),*rest in targets])
    p={"incumbent":np.array([r[2] for r in targets]),**{k:np.array([forecast(r[0],m) for r in targets]) for k,m in models.items()}}
    scores={};ll={}
    for k,v in p.items():
        ll[k]=-np.log(v[np.arange(len(y)),y].clip(1e-8))
        draw=np.mean((v[:,1]-(y==1))**2);base=float(np.mean(y==1)*(1-np.mean(y==1)))
        scores[k]={"ll":float(ll[k].mean()),"brier":float(np.mean(np.sum((v-np.eye(3)[y])**2,axis=1))),"draw_brier":float(draw),"draw_BSS_vs_eval_base_rate":float(1-draw/base) if base else None}
    blocks=collections.defaultdict(lambda:[0.,0])
    for r,delta in zip(targets,ll["joint_dc"]-ll["incumbent"]):blocks[r[3]][0]+=float(delta);blocks[r[3]][1]+=1
    a=np.array(list(blocks.values()));rng=np.random.default_rng(6);q=a[rng.integers(len(a),size=(2000,len(a)))].sum(axis=1)
    return {"train":len(train),"matched":len(targets),"eligible_receipts":sum(map(len,queries.values())),"excluded":dict(excluded),"source_coverage":coverage,"scores":scores,"rho":float(models["joint_dc"][-1][-1]),"joint_vs_incumbent_ll_ci":np.quantile(q[:,0]/q[:,1],[.025,.975]).tolist(),"historical_only":True,"promotion_eligible":False,"no_npxg_or_xi":True,"source":"open-matchday (noncommercial research, source attribution retained)"}
def main():
    p=argparse.ArgumentParser();p.add_argument("--root",required=True);p.add_argument("--out",required=True)
    a=p.parse_args();r=run(a.root);Path(a.out).write_text(json.dumps(r,indent=2));print("SOCCER_JOINT_SHOT_REPLAY",json.dumps(r,sort_keys=True))
if __name__=="__main__":main()
