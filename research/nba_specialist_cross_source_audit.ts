/** December 23 pinned source replay, NOT a newly observed live/deployed board. */
import {readFileSync,mkdirSync,writeFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {composeNbaSpecialists} from '../server/nbaSpecialist.ts';
import {loadNbaV3Shadow} from '../server/nbaV3Shadow.ts';
import {overlayLatestRun,LATEST_FILE,V4_LATEST_FILE,V5_LATEST_FILE} from '../server/nbaV3Latest.ts';
import {wholeStatProjection} from '../src/lib/wholeStatProjection.ts';
const asof='2026-12-24T01:10:04.014Z',now=Date.parse(asof);
const games=new Set(['401910183','401910184','401910185','401910186']);
const base=loadNbaV3Shadow(new Date(now));
const limit=(s:any)=>({...s,games:s.games.filter((g:any)=>games.has(String(g.game_id)))});
const sets={V3:limit(overlayLatestRun(base,LATEST_FILE,now,'LATEST_RUN')),V4:limit(overlayLatestRun(base,V4_LATEST_FILE,now,'V4_LATEST')),V5:limit(overlayLatestRun(base,V5_LATEST_FILE,now,'V5_LATEST'))};
const report=JSON.parse(readFileSync('docs/nba_v5_latest/information_receipt.json','utf8'));
const original=limit(base);
const board=composeNbaSpecialists(original,sets.V3,sets.V4,sets.V5,now);
const by=new Map<string,any>();
for(const [owner,src] of Object.entries(sets))for(const game of src.games)for(const r of game.rows){
 const key=[game.game_id,r.team_id,r.player_id].join('|');
 const rec=by.get(key)??{game_id:game.game_id,team_id:r.team_id,player_id:r.player_id,player:r.player,models:{}};
 const m=rec.models[owner]??{source_at:game.forecast_at_utc,status:[],p:[],markets:[]};
 m.status.push(r.reported_status);m.p.push(r.p_active);m.markets.push(r.market);
 rec.models[owner]=m;by.set(key,rec);
}
let missing=0,triplets=0,internal=0,outDis=0,p10=0;
const diffs=[],official=[];
for(const rec of by.values()){
 const values=Object.values(rec.models) as any[];
 if(values.length!==3)missing++;else triplets++;
 for(const m of values){m.status=[...new Set(m.status)];m.p=[...new Set(m.p)];if(m.status.length!==1||m.p.length!==1)internal++;}
 const p=values.flatMap(m=>m.p);
 const out=values.some(m=>m.status.includes('OUT')),notout=values.some(m=>m.status.some((x:any)=>x!=='OUT'));
 const flag=out&&notout;if(flag)outDis++;
 const delta=Math.max(...p)-Math.min(...p);if(delta>=.1)p10++;
 const sourceRange=(Math.max(...values.map(m=>Date.parse(m.source_at)))-Math.min(...values.map(m=>Date.parse(m.source_at))))/1000;
 const reports=(report[rec.game_id]?.reports??[]).filter((r:any)=>String(r.player_id)===String(rec.player_id)&&String(r.team_id)===String(rec.team_id)&&r.source==='official_nba_injury_report');
 const evidence=reports.map((r:any)=>({reason:r.reason,status:r.status,published_at:r.published_at,report_url:r.report_url}));
 if(flag||delta>=.1)diffs.push({...rec,pdelta:delta,out_status_conflict:flag,source_ts_range_s:sourceRange,official_evidence:evidence});
 const officialOut=reports.filter((r:any)=>r.status==='OUT'&&Date.parse(r.published_at)<=Math.min(...values.map(m=>Date.parse(m.source_at))));
 if(officialOut.length)official.push({...rec,nonzero_models:Object.entries(rec.models).filter(([_,m]:any)=>m.p.some((p:number)=>p>0)).map(([k])=>k),not_out_models:Object.entries(rec.models).filter(([_,m]:any)=>m.status.some((s:string)=>s!=='OUT')).map(([k])=>k),official_evidence:evidence});
}
const floor:any={points:6,rebounds:3,assists:2,three_pointers_made:1};
const rank=[];let v3N=0,v3Max=0,v3Over=0,v3Near100=0,v3MinActive=1;
for(const g of board.games){
 const rows=g.rows.flatMap((row:any)=>{
  const target=wholeStatProjection(row.mean);if(target<floor[row.market])return [];
  const cdf=row.cdf_lattice.cdf,raw=target<=cdf.length?1-cdf[target-1]:0,p=row.p_active;
  const reach=row.reach_probabilities,matching=reach?.whole_projection===target&&Number.isFinite(reach.probability_including_dnp);
  const A=matching?reach.probability_including_dnp:raw;
  const conditional=row.specialist_model==='V3'?(p>0?raw/p:null):reach?.whole_projection===target&&Number.isFinite(reach.probability_if_playing)?reach.probability_if_playing:raw;
  const unconditional=row.specialist_model==='V3'?raw:conditional===null?null:conditional*p;
  if(row.specialist_model==='V3'&&conditional!==null){v3N++;v3Max=Math.max(v3Max,conditional);v3Over+=+(conditional>1+1e-6);v3Near100+=+(conditional>=.95);v3MinActive=Math.min(v3MinActive,p);}
  return [{player:row.player,pid:row.player_id,team:row.team_id,market:row.market,owner:row.specialist_model,target,p,A,conditional,unconditional}];
 });
 const cmp=(a:any,b:any,k:string)=>b[k]-a[k]||a.player.localeCompare(b.player)||a.market.localeCompare(b.market);
 const cards:any={};
 for(const [n,k,cut] of [['A','A',0],['Bcond','conditional',0],['Bcond75','conditional',.75],['Buncond','unconditional',0]] as const){
  const pool=rows.filter((r:any)=>r[k]!==null&&r[k]>=0&&r[k]<=1+1e-6&&r.p>=cut);
  cards[n]=pool.sort((a:any,b:any)=>cmp(a,b,k)).slice(0,4).map((x:any)=>({...x,rank_prob:x[k]}));
 }
 rank.push({game_id:g.game_id,rows:rows.length,source_at:g.specialist_source_asof,missing_markets:g.missing_markets,cards});
}
const summary={schema:'NBA_FROZEN_CROSS_SOURCE_REPLAY_V1',asof,source_commit:process.env.GITHUB_SHA,source_files:[LATEST_FILE,V4_LATEST_FILE,V5_LATEST_FILE].map(path=>({path:path.split('/').slice(-3).join('/'),sha256:createHash('sha256').update(readFileSync(path)).digest('hex')})),games:rank,players:by.size,triplets,missing,within_model_status_or_pactive_variation:internal,cross_model_out_conflicts:outDis,pactive_delta_ge_10pp:p10,official_out_records:official.length,official_out_nonzero_any:official.filter(r=>r.nonzero_models.length).length,official_out_notout_any:official.filter(r=>r.not_out_models.length).length,official_out_conflicts:official.filter(r=>r.nonzero_models.length||r.not_out_models.length),quarantined_out_rows:board.quarantined_out_rows,quarantine_anomalies:board.quarantined_out_rows.filter((r:any)=>r.nonzero_projection_anomaly||r.availability_anomaly),v3_conditional:{n:v3N,max:v3Max,over_1:v3Over,ge_95:v3Near100,min_pactive:v3MinActive},diffs};
mkdirSync('observer_output',{recursive:true});writeFileSync('observer_output/frozen_cross_source_replay.json',JSON.stringify(summary,null,2));
console.log('NBA_CROSS_SOURCE_SUMMARY '+JSON.stringify({...summary,quarantined_out_rows:undefined,diffs:undefined}));
