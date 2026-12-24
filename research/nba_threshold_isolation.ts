/** Frozen-source threshold plumbing only. No new forecasts or parameter search. */
import {readFileSync,existsSync,mkdirSync,writeFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {composeNbaSpecialists} from '../server/nbaSpecialist.ts';
import {loadNbaV3Shadow} from '../server/nbaV3Shadow.ts';
import {overlayLatestRun,LATEST_FILE,V4_LATEST_FILE,V5_LATEST_FILE} from '../server/nbaV3Latest.ts';
import {wholeStatProjection} from '../src/lib/wholeStatProjection.ts';
const asof='2026-12-24T01:10:04.014Z',now=Date.parse(asof);
const ids=new Set(['401910183','401910184','401910185','401910186']);
const base=loadNbaV3Shadow(new Date(now));
const limit=(s:any)=>({...s,games:s.games.filter((g:any)=>ids.has(String(g.game_id)))});
const sets={V3:limit(overlayLatestRun(base,LATEST_FILE,now,'LATEST_RUN')),V4:limit(overlayLatestRun(base,V4_LATEST_FILE,now,'V4_LATEST')),V5:limit(overlayLatestRun(base,V5_LATEST_FILE,now,'V5_LATEST'))};
const board=composeNbaSpecialists(limit(base),sets.V3,sets.V4,sets.V5,now);
const stat:any={points:'pts',rebounds:'reb',assists:'ast',three_pointers_made:'tpm'};
const floors:any={points:6,rebounds:3,assists:2,three_pointers_made:1};
const hash=(p:string)=>createHash('sha256').update(readFileSync(p)).digest('hex');
const check=(condition:boolean,message:string)=>{if(!condition)throw Error(message);};
const file='nba/data/nba_v4_games_2026_27.jsonl';
const parseLines=(p:string):any[]=>existsSync(p)?readFileSync(p,'utf8').split('\n').filter(Boolean).map(line=>JSON.parse(line)):[];
const hist=parseLines(file),finalFile=process.argv[2]??'observer_output/official_finals.jsonl';
const finals=parseLines(finalFile);
const k=(gid:any,r:any)=>[String(gid),String(r.team_id),String(r.player_id),r.market].join('|');
const histSorted=hist.filter(g=>String(g.season_type)==='2'&&!ids.has(String(g.game_id))).sort((a,b)=>Date.parse(b.date)-Date.parse(a.date));
const sourceTs=new Map<string,number>();
for(const src of Object.values(sets))for(const g of src.games)sourceTs.set(String(g.game_id),Math.min(sourceTs.get(String(g.game_id))??Infinity,Date.parse(g.forecast_at_utc)));
function external(gid:string,pid:string,market:string){
  const before=sourceTs.get(gid)!-12*3600_000; // conservative completion lag; archived history was already present
  const past=[];
  for(const g of histSorted){if(!(Date.parse(g.date)<=before))continue;const p=g.players.find((p:any)=>String(p.id)===pid&&p.min>0);if(p&&Number.isFinite(p[stat[market]])){past.push({game_id:String(g.game_id),date:g.date,v:p[stat[market]],minutes:p.min});if(past.length===10)break;}}
  if(past.length!==10)return null;
  const mean=past.reduce((s,x)=>s+x.v,0)/10;
  const trailing10_minutes=past.reduce((s,x)=>s+x.minutes,0)/10;
  return {trailing10_minutes,line:Math.floor(mean)+.5,target:Math.floor(mean)+1,mean,prior_ids:past.map(x=>x.game_id),latest_prior:past[0].date,source:'PINNED_COMPLETED_BOXES_LAST10_PLAYED_12H_LAG'};
}
const condMean=(r:any,m:string)=>m==='V3'?(r.p_active>0?r.mean/r.p_active:null):r.mean;
function condCdf(r:any,m:string,j:number):number|null{
  const c=r.cdf_lattice?.cdf;
  if(!Array.isArray(c)||j<0||j>=c.length||!(r.p_active>0))return null;
  const raw=m==='V3'?1-(1-c[j])/r.p_active:c[j];
  if(!Number.isFinite(raw)||raw< -1e-6||raw>1+1e-6)return null;
  return Math.max(0,Math.min(1,raw));
}
function prob(r:any,m:string,t:number){if(t<1)return null;const c=condCdf(r,m,t-1);return c===null?null:1-c;}
function band(p:number){return p<.75?'<75':p<.90?'75-<90':p<.95?'90-<95':'95+';}
function mean(xs:number[]){return xs.length?xs.reduce((a,b)=>a+b,0)/xs.length:null;}
const outcomes=new Map<string,any>();const finalAudit:any={};
for(const g of finals){
 const gid=String(g.game_id);if(!ids.has(gid))continue;
 const h=g.players.filter((p:any)=>String(p.team)===String(g.home.id)),a=g.players.filter((p:any)=>String(p.team)===String(g.away.id));
 const complete=[h,a].every((x,i)=>x.length>=5&&x.reduce((s:number,p:any)=>s+p.pts,0)===(i===0?g.home.score:g.away.score)&&x.reduce((s:number,p:any)=>s+p.min,0)>=239);
 finalAudit[gid]={complete,home:g.home.id,away:g.away.id,date:g.date,players:g.players.length};
 if(!complete)continue;
 for(const p of g.players){const key=[gid,String(p.team),String(p.id)].join('|');check(!outcomes.has(key),'DUPLICATE_FINAL_PLAYER');outcomes.set(key,p);}
}
const rowAudit:any[]=[];const cards:any[]=[];
for(const g of board.games){
 const rows:any[]=[];
 for(const r of g.rows){
  const m=r.specialist_model,gid=String(g.game_id),native=wholeStatProjection(r.mean);
  if(native<floors[r.market])continue;  // fixed baseline candidate set, not re-filtered by alternative targets
  const mu=condMean(r,m);if(mu===null)continue;
  const cond=wholeStatProjection(mu),half=Math.floor(mu)+1,ext=external(gid,String(r.player_id),r.market);
  const t:any={E1:native,E2:cond,E2half:half,E3:ext?.target??null};
  const probs:any={};for(const [c,v] of Object.entries(t))probs[c]=v===null?null:prob(r,m,v as number);
  const min=m==='V5'?r.minutes_mean:r.conditional_minutes_mean;
  const minute_delta=ext&&Number.isFinite(min)?min-ext.trailing10_minutes:null;
  const one={projected_minutes:min??null,minutes_basis:m==='V3'?'ROLE_PRIOR_CONDITIONAL_MINUTES':m==='V4'?'CONDITIONAL_MINUTES_HEAD':'EMPIRICAL_PLAYED_MINUTES',minute_delta,minutes_group:minute_delta===null?'unavailable':minute_delta>=4?'increase_ge4':minute_delta<=-4?'decrease_ge4':'steady_abs_lt4',key:k(gid,r),game_id:gid,model:m,market:r.market,player:r.player,p:r.p_active,band:band(r.p_active),mu_cond:mu,mu_uncond:m==='V3'?r.mean:r.mean*r.p_active,delta_native:mu-native,delta_cond:mu-cond,external:ext,native,cond,half,targets:t,probabilities:probs,compressed:native<cond,half_line:Math.floor(mu)+.5};
  rows.push(one);rowAudit.push(one);
 }
 const common=rows.filter(r=>r.p>=.75&&Object.values(r.probabilities).every(p=>p!==null));
 const selectors:any={};
 for(const c of ['E1','E2','E2half','E3']){
   selectors[c]=[...common].sort((a,b)=>b.probabilities[c]-a.probabilities[c]||a.key.localeCompare(b.key)).slice(0,4);
 }
 cards.push({game_id:g.game_id,baseline_n:rows.length,paired_eligible:common.length,selectors});
}
const byBand:any={};for(const r of rowAudit){const key=r.model+'|'+r.band;const c=byBand[key]??={n:0,compressed:0};c.n++;c.compressed+=+r.compressed;}
const cardStats:any={};for(const c of ['E1','E2','E2half','E3']){
 const sel=cards.flatMap(g=>g.selectors[c]);const counts:any={};for(const r of sel)counts[r.market]=(counts[r.market]??0)+1;
 const graded=sel.map(r=>({r,actual:outcomes.get(r.key.split('|').slice(0,3).join('|'))})).filter(x=>x.actual);
 cardStats[c]={n:sel.length,markets:counts,one_plus_3pm:sel.filter(r=>r.market==='three_pointers_made'&&r.targets[c]===1).length,mean_p:mean(sel.map(r=>r.probabilities[c])),mean_participation:mean(sel.map(r=>r.p)),played_outcomes_n:graded.length,hits:graded.filter(x=>x.actual[stat[x.r.market]]>=x.r.targets[c]).length,mean_mu_minus_threshold:mean(sel.map(r=>r.mu_cond-r.targets[c])),changed_vs_E1:cards.reduce((n,g)=>n+g.selectors[c].filter(r=>!g.selectors.E1.some(x=>x.key===r.key)).length,0)};
}
const e3Groups:any={};
for(const r of cards.flatMap(g=>g.selectors.E3)){
 const grp=e3Groups[r.minutes_group]??={n:0,played:0,hits:0,mean_p:0};
 grp.n++;grp.mean_p+=r.probabilities.E3;
 const actual=outcomes.get(r.key.split('|').slice(0,3).join('|'));
 if(actual){grp.played++;grp.hits+=+(actual[stat[r.market]]>=r.targets.E3);}
}
for(const g of Object.values(e3Groups) as any[])g.mean_p/=g.n;
const roundingAttribution={all_211:rowAudit.length,ordinary_05_differs_from_06:rowAudit.filter(r=>Math.floor(r.mu_cond+.5)!==r.cond).length,half_point_differs_from_06:rowAudit.filter(r=>r.half!==r.cond).length,eligible_common:cards.reduce((n,g)=>n+g.paired_eligible,0)};
const cross=new Map<string,any>();for(const [m,src] of Object.entries(sets))for(const g of src.games)for(const r of g.rows){
 if(r.market!=='points')continue;
 const key=k(g.game_id,r);const rec=cross.get(key)??{key,gid:String(g.game_id),pid:String(r.player_id),player:r.player,models:{}};
 rec.models[m]={row:r,ts:g.forecast_at_utc};cross.set(key,rec);
}
const crossRows:any[]=[];const modelNames=['V3','V4','V5'];const counters:any={union:cross.size,all3:0,all3_positive_not_out:0,all3_floor75:0,all3_external:0,played_final:0,full_crps_all3:0};
for(const rec of cross.values()){
 if(!modelNames.every(m=>rec.models[m]))continue;counters.all3++;
 if(!modelNames.every(m=>rec.models[m].row.reported_status!=='OUT'&&rec.models[m].row.p_active>0))continue;counters.all3_positive_not_out++;
 if(!modelNames.every(m=>rec.models[m].row.p_active>=.75))continue;counters.all3_floor75++;
 const ext=external(rec.gid,rec.pid,'points');if(!ext)continue;
 const models:any={};const limit=Math.min(...modelNames.map(m=>rec.models[m].row.cdf_lattice.cdf.length));
 const valid=modelNames.every(m=>prob(rec.models[m].row,m,ext.target)!==null&&condCdf(rec.models[m].row,m,limit-1)!==null);
 if(!valid)continue;counters.all3_external++;
 const actual=outcomes.get(rec.key.split('|').slice(0,3).join('|'));const y=actual?.pts;
 // Discrete CRPS is sum_k (F(k)-1{y<=k})^2. If any tail is not proven
 // complete use a paired restricted score on the exact same k support.
 // Legacy archived distributions can force the last bin to one or trim tails; never certify full CRPS from that.
 const full=false;
 if(Number.isFinite(y)){counters.played_final++;if(full)counters.full_crps_all3++;}
 for(const m of modelNames){const r=rec.models[m].row,mu=condMean(r,m),p=prob(r,m,ext.target)!;
  const z:any={mu_cond:mu,p,participation:r.p_active,forecast_at:rec.models[m].ts,cdf_len:r.cdf_lattice.cdf.length};
  if(Number.isFinite(y)){
    z.ae=Math.abs(y-mu!);z.se=(y-mu!)**2;const ev=+(y>=ext.target);z.brier=(p-ev)**2;
    const pp=Math.max(1e-12,Math.min(1-1e-12,p));z.ll=-(ev*Math.log(pp)+(1-ev)*Math.log(1-pp));
    let crps=0;for(let j=0;j<limit;j++){const F=condCdf(r,m,j);check(F!==null,'INVALID_CDF');crps+=(F!-(+(y<=j)))**2;}
    z.restricted_crps=crps;if(full)z.full_crps=crps;
  }models[m]=z;
 }
 crossRows.push({key:rec.key,player:rec.player,game_id:rec.gid,external:ext,y:y??null,common_cdf_support_max:limit-1,full_crps:full,models});
}
const pointsMetrics:any={};for(const m of modelNames){
 const rows=crossRows.filter(r=>r.y!==null).map(r=>r.models[m]);
 const full=rows.filter(r=>r.full_crps!==undefined);
 pointsMetrics[m]={n:rows.length,mae:mean(rows.map(r=>r.ae)),rmse:rows.length?Math.sqrt(mean(rows.map(r=>r.se))!):null,brier:mean(rows.map(r=>r.brier)),logloss:mean(rows.map(r=>r.ll)),restricted_crps:mean(rows.map(r=>r.restricted_crps)),full_crps_n:full.length,full_crps:mean(full.map(r=>r.full_crps))};
}
// Archived source roster supplies total prior games; this cannot uniquely
// distinguish team-specific eligibility, multiple-team history, or recency.
const missing:any[]=[];
for(const g of sets.V5.games){const parent=sets.V3.games.find(x=>String(x.game_id)===String(g.game_id));if(!parent)continue;
 const seen=new Set(parent.rows.map(r=>String(r.team_id)+'|'+String(r.player_id)));
 const seen5=new Set();for(const r of g.rows){
   const id=String(r.team_id)+'|'+String(r.player_id);if(seen.has(id)||seen5.has(id))continue;seen5.add(id);
   const source=(parent.source_roster?.[String(r.team_id)]??[]).find(x=>String(x.player_id)===String(r.player_id));
   const n=source?.prior_box_games??null;
   const actual=outcomes.get([String(g.game_id),String(r.team_id),String(r.player_id)].join('|'));
   const finalVerified=finalAudit[String(g.game_id)]?.complete===true;
   missing.push({actual_minutes:actual?.min??null,final_verified:finalVerified,played_box_observed:!!actual,game_id:String(g.game_id),player:r.player,player_id:String(r.player_id),team_id:String(r.team_id),v3_prior_boxes:n,v5_prior_history:r.prior_history_n??null,proven_reason:n!==null&&n<5?'V3_TOTAL_PRIOR_BOXES_BELOW_5':'V3_TEAM_HISTORY_OR_RECENCY_REASON_NOT_RECORDED',present_in_v3_source:!!source});
 }
}
const omittedMinutes={n:missing.length,final_verified:missing.filter(r=>r.final_verified).length,played_box_observed:missing.filter(r=>r.played_box_observed).length,minutes_ge12:missing.filter(r=>r.actual_minutes>=12).length,minutes_ge20:missing.filter(r=>r.actual_minutes>=20).length,minutes_ge30:missing.filter(r=>r.actual_minutes>=30).length,played_mean_minutes:mean(missing.filter(r=>r.played_box_observed).map(r=>r.actual_minutes)),players_played:missing.filter(r=>r.played_box_observed).map(r=>({player:r.player,minutes:r.actual_minutes,prior_boxes:r.v3_prior_boxes,reason:r.proven_reason}))};
const missCounts:any={};for(const r of missing)missCounts[r.proven_reason]=(missCounts[r.proven_reason]??0)+1;
check(rowAudit.length===211,'ORIGINAL_211_POOL_CHANGED');
check(rowAudit.filter(r=>r.model==='V3'&&r.compressed).length===58,'ORIGINAL_58_COMPRESSED_CHANGED');
check(Object.values(sets).every(s=>s.games.length===4),'FOUR_GAME_PARITY');
mkdirSync('observer_output',{recursive:true});
const summary={schema:'NBA_E1_E2_E3_PINNED_PLUMBING_V1',asof,source_files:[LATEST_FILE,V4_LATEST_FILE,V5_LATEST_FILE].map(p=>({file:p.split('/').slice(-3).join('/'),sha256:hash(p)})),source_history_rows:hist.length,source_history_sha256:existsSync(file)?hash(file):null,final_source_sha256:existsSync(finalFile)?hash(finalFile):null,finalAudit,byBand,cardStats,roundingAttribution,e3Groups,omittedMinutes,pointsCohort:counters,pointsMetrics,missingCounts:missCounts,notes:['half-line E2half is model-specific only; E3 independent prior box line','no same availability hash in historical replay','only played matched points rows graded; final-only exact identity and full roster score check','restricted CRPS uses same available lattice per row; legacy terminal bin cannot certify full CRPS; restricted score only']};
writeFileSync('observer_output/e_threshold_summary.json',JSON.stringify(summary,null,2));
writeFileSync('observer_output/e_threshold_rows.json',JSON.stringify({rowAudit,cards,points:crossRows,missing},null,2));
console.log('NBA_E_THRESHOLD_RESULT '+JSON.stringify(summary));
