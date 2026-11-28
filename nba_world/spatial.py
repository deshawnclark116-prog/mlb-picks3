"""Independent shot-location history, paired chronology, strict source checks.

Coordinates are treated as recorded feed coordinates, not asserted physical
distances or optical tracking. Use raw-coordinate-independent empirical
spatial bins derived from training observations only. No current game shots
are ever used as predictors.
"""
import argparse,collections,datetime as dt,hashlib,json,math,urllib.request
from pathlib import Path
import numpy as np
import pyarrow.parquet as pq
from nba_world.data import read,teams,date,played,val,MARKETS
from nba_world.distribution import RoleState,rows_for
from nba_world.action_lab import Arm
from nba_world.evaluate import mean,boot

URL="https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_shots/shots_{}.parquet"
COLS=["game_id","team_id","athlete_id_1","type_text","scoring_play","score_value","coordinate_x","coordinate_y"]
TRAIN_END="2025-02-01";CAL_END="2025-04-15";TEST_START="2025-10-22";TEST_END="2026-04-15"
def download(year,path):
    url=URL.format(year);dst=Path(path)/f"shots_{year}.parquet"
    req=urllib.request.Request(url,headers={"User-Agent":"NBAWorldResearch/1.0"})
    if not dst.exists():
        with urllib.request.urlopen(req,timeout=90) as r, dst.open("wb") as f:
            while True:
                chunk=r.read(1024*1024)
                if not chunk:break
                f.write(chunk)
    return dst,{"url":url,"bytes":dst.stat().st_size,"sha256":hashlib.sha256(dst.read_bytes()).hexdigest()}
def finite(x):
    try:return math.isfinite(float(x)) and abs(float(x))<=100
    except (ValueError,TypeError):return False
def load_shots(games,years,path):
    by={str(g["game_id"]):g for g in games};out=collections.defaultdict(lambda:collections.defaultdict(list));audit={};train_xy=[]
    for year in years:
        fp,rec=download(year,path);p=pq.ParquetFile(fp)
        if not set(COLS)<=set(p.schema_arrow.names):raise ValueError("missing shot fields")
        counts=collections.Counter();types=collections.Counter()
        for batch in p.iter_batches(batch_size=50000,columns=COLS):
            for r in batch.to_pylist():
                counts["source_rows"]+=1
                gid=str(r["game_id"]);tid=str(r["team_id"]);pid=str(r["athlete_id_1"])
                if gid not in by:continue
                typ=str(r["type_text"] or "").casefold();types[typ]+=1
                if "free throw" in typ or "freethrow" in typ:
                    counts["free_throw_rows"]+=1;continue
                if not pid.isdigit() or tid not in teams(by[gid]):
                    counts["invalid_identity"]+=1;continue
                made=r["scoring_play"]
                if not isinstance(made,bool):
                    counts["unknown_scoring_flag"]+=1;continue
                if made and r["score_value"] not in (2,3):
                    counts["unrecognized_make_value"]+=1;continue
                x,y=r["coordinate_x"],r["coordinate_y"]
                xy=(float(x),float(y)) if finite(x) and finite(y) else None
                out[gid][(tid,pid)].append((xy,made,r["score_value"]))
                counts["field_goal_rows"]+=1
                if xy:counts["valid_coordinates"]+=1
        audit[str(year)]={**rec,"counts":dict(counts),"most_common_shot_types":types.most_common(20)}
    verified={};qc=collections.Counter()
    for gid,rows in out.items():
        g=by[gid];result={}
        for t in teams(g):
            for pid,p in played(g,t).items():
                shots=rows.get((t,pid),[]);n=int(val(p,"fga"));made=int(val(p,"fgm"));three=int(val(p,"tpm"))
                qc["player_games"]+=1
                if len(shots)!=n or sum(s[1] for s in shots)!=made or sum(s[1] and s[2]==3 for s in shots)!=three:
                    qc["count_mismatch"]+=1;continue
                valid=[(xy,make) for xy,make,_ in shots if xy is not None]
                if n and len(valid)<.80*n:
                    qc["low_coordinate_coverage"]+=1;continue
                qc["verified_player_games"]+=1
                qc["verified_shots"]+=len(valid)
                if not valid:continue
                result[(t,pid)]=valid
                if date(g).isoformat()<TRAIN_END:train_xy.extend(xy for xy,_ in valid)
        if result:verified[gid]=result
    if len(train_xy)<10000:raise ValueError("shot training coordinates insufficient")
    xy=np.asarray(train_xy);edges=[np.unique(np.quantile(xy[:,j],[.2,.4,.6,.8])).tolist() for j in range(2)]
    if any(len(e)<2 for e in edges):raise ValueError("degenerate spatial coordinates")
    audit["reconciliation"]=dict(qc);audit["training_grid_edges"]=edges
    audit["training_coordinate_percentiles"]={str(j):np.quantile(xy[:,j],[0,.01,.5,.99,1]).tolist() for j in range(2)}
    return verified,edges,audit
class Shots:
    def __init__(self,verified,edges):
        self.verified=verified;self.edges=edges;self.k=(len(edges[0])+1)*(len(edges[1])+1)
        self.player=collections.defaultdict(list);self.offense=collections.defaultdict(list);self.allowed=collections.defaultdict(list)
        self.audit=collections.Counter()
    def vector(self,shots):
        a=np.zeros(2*self.k)
        for (x,y),made in shots:
            ix=np.searchsorted(self.edges[0],x,side="right");iy=np.searchsorted(self.edges[1],y,side="right")
            n=int(ix*(len(self.edges[1])+1)+iy);a[n]+=1;a[self.k+n]+=int(made)
        return a
    def add(self,g):
        rows=self.verified.get(str(g["game_id"]),{});ts=teams(g)
        for j,t in enumerate(ts):
            vv=[]
            total=sum(val(p,"fga") for p in played(g,t).values())
            for (team,pid),shots in rows.items():
                if team!=t:continue
                x=self.vector(shots);self.player[pid].append(x);vv.append(x)
            if vv and sum(v[:self.k].sum() for v in vv)>=.8*total:
                v=np.sum(vv,axis=0);self.offense[t].append(v);self.allowed[ts[1-j]].append(v)
                self.audit["verified_team_games"]+=1
            else:self.audit["missing_team_spatial"]+=1
    def feature(self,pid,t,opp):
        out=[]
        for history,n in ((self.player[pid],5),(self.player[pid],20),(self.offense[t],15),(self.allowed[opp],15)):
            a=history[-n:];out.append(len(a))
            if not a:out.extend([np.nan]*(3*self.k));continue
            x=np.sum(a,axis=0);attempt=x[:self.k];makes=x[self.k:]
            out.extend((attempt/max(1.,attempt.sum())).tolist())
            out.extend((attempt/len(a)).tolist())
            out.extend(((makes+1)/(attempt+2)).tolist())
        return np.asarray(out,np.float32)
def make_rows(games,verified,edges):
    h=RoleState();s=Shots(verified,edges);i=0;out=[];coverage=collections.Counter()
    for g in games:
        d=date(g);ds=d.isoformat()
        if ds>=TEST_END:break
        cutoff=d-dt.timedelta(days=1)
        while i<len(games) and date(games[i])<cutoff:h.add(games[i]);s.add(games[i]);i+=1
        if ds<"2023-11-01" or (CAL_END<=ds<TEST_START):continue
        ts=teams(g);roster={t:h.roster(t) for t in ts}
        if any(len(v)<5 for v in roster.values()):continue
        owner={p:t for t,ps in roster.items() for p in ps}
        for pid,(f,a,y,mn) in rows_for(g,h,roster).items():
            t=owner[pid];z=s.feature(pid,t,ts[1-ts.index(t)])
            hist=h.players.get(pid,[])[-10:]
            emp=np.mean([[val(p,k) for k in ("pts","reb","ast","tpm")] for _,p in hist],axis=0) if hist else np.zeros(4)
            out.append({"f":np.r_[f,z],"k":len(f),"active":a,"y":y,"minutes":mn,"date":ds,
                        "game":str(g["game_id"]),"pid":pid,"emp":emp,"spatial_n":len(s.player[pid])})
        coverage["games"]+=1
    return out,dict(coverage),dict(s.audit)
def metrics(rows,arms):
    y=np.stack([r["y"] for r in rows]);active=np.array([r["active"] for r in rows])
    pred={k:v.predict(rows) for k,v in arms.items()}
    output={}
    for j,m in enumerate(MARKETS):
        ks=np.arange(1,(51,23,19,13)[j]);truth=(y[:,j,None]>=ks)&active[:,None]
        brier={};error={};fixed={}
        targets=np.floor(np.array([r["emp"][j] for r in rows])+.4).astype(int)
        mask=(targets>=(6,3,2,1)[j])&(targets<=ks[-1])
        for k,arm in arms.items():
            pa,mn,mu=pred[k];z=(ks[None,:]-.5-mu[:,j,None])/np.sqrt(1+mu[:,j,None]);res=arm.res[j]
            p=(len(res)-np.searchsorted(res,z,side="left")+1)/(len(res)+2);p*=pa[:,None]
            brier[k]=np.mean((p-truth)**2,axis=1);error[k]=np.abs(mu[:,j]-y[:,j])
            idx=np.where(mask)[0];fixed[k]=(p[idx,targets[idx]-1]-truth[idx,targets[idx]-1])**2
        ids=np.where(active)[0];fx=np.where(mask)[0]
        output[m]={"n":len(rows),"played":int(active.sum()),"fixed_target_n":int(mask.sum()),
            "mae":{k:float(np.mean(v[active])) for k,v in error.items()},
            "grid_brier":{k:float(np.mean(v)) for k,v in brier.items()},
            "fixed_target_brier":{k:float(np.mean(v)) for k,v in fixed.items()},
            "spatial_mae_gain_ci":boot([(rows[i]["game"],float(error["box"][i]-error["spatial"][i])) for i in ids]),
            "spatial_grid_gain_ci":boot([(r["game"],float(brier["box"][i]-brier["spatial"][i])) for i,r in enumerate(rows)]),
            "spatial_fixed_gain_ci":boot([(rows[i]["game"],float(fixed["box"][k]-fixed["spatial"][k])) for k,i in enumerate(fx)])}
    return output
def main():
    p=argparse.ArgumentParser();p.add_argument("--games",action="append",required=True);p.add_argument("--years",type=int,nargs="+",required=True)
    p.add_argument("--cache",required=True);p.add_argument("--out",required=True);a=p.parse_args()
    Path(a.cache).mkdir(parents=True,exist_ok=True);games=read(a.games)
    verified,edges,audit=load_shots(games,a.years,a.cache)
    print("SPATIAL_SOURCE_AUDIT",json.dumps(audit),flush=True)
    if audit["reconciliation"]["verified_player_games"]<10000:raise ValueError("too few verified shot rows")
    rows,c,sc=make_rows(games,verified,edges)
    tr=[r for r in rows if r["date"]<TRAIN_END];ca=[r for r in rows if TRAIN_END<=r["date"]<CAL_END];te=[r for r in rows if r["date"]>=TEST_START]
    if len(tr)<20000 or len(ca)<1000 or len(te)<20000:raise ValueError("incomplete chronology")
    print("SPATIAL_SPLIT",len(tr),len(ca),len(te),flush=True)
    arms={k:Arm(tr,ca,b) for k,b in (("box",False),("spatial",True))}
    result={"schema":"NBA_WORLD_SPATIAL_V1","source_audit":audit,"history_coverage":sc,"train_rows":len(tr),
        "cal_rows":len(ca),"test_rows":len(te),"test_games":len({r["game"] for r in te}),
        "test_players_with_spatial_history":sum(r["spatial_n"]>0 for r in te),
        "metrics":metrics(te,arms),"promotion_allowed":False,
        "limits":["recorded feed spatial bins, not verified physical shot distances or optical tracking",
        "strict prior-date history; test season was used elsewhere in model development",
        "same box-only and spatial training/calibration/test cohorts","not actual archived live pretip rosters"]}
    Path(a.out).write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2),flush=True)
if __name__=="__main__":main()
