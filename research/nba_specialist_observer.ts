/** Read-only prospective receipt, using production server composition and exact UI selection.
 * Without an explicitly configured deployed endpoint this is SOURCE REPLAY, not
 * a certification of any user's Google AI Studio preview. */
import {readFileSync,writeFileSync,mkdirSync,unlinkSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {nbaSpecialistHandler} from '../server/nbaSpecialist.ts';
const hash=(x:string)=>createHash('sha256').update(x).digest('hex');
const ui=readFileSync('src/components/NbaSpecialistPanel.tsx','utf8');
const from=ui.indexOf('function chance('), to=ui.indexOf('export default function');
if(from<0||to<from)throw Error('UI_SOURCE_CHANGED');
const floor=ui.split('\n').find(x=>x.startsWith('const floor:'));
if(!floor)throw Error('UI_FLOOR_SOURCE_CHANGED');
const temp='research/.nba_specialist_scoring.generated.ts';
writeFileSync(temp,"import {wholeStatProjection} from '../src/lib/wholeStatProjection.ts';\ntype Row=any;type Game=any;type Market='points'|'rebounds'|'assists'|'three_pointers_made';\n"+floor+'\n'+ui.slice(from,to)+'\nexport {scored};\n');
const {scored}=await import('./.nba_specialist_scoring.generated.ts');
try{
 const started=new Date().toISOString();
 const endpoint=process.env.NBA_SPECIALIST_OBSERVER_URL;
 let body:string,status=200;
 if(endpoint){
  const u=new URL(endpoint);if(u.protocol!=='https:'||u.username||u.password)throw Error('UNSAFE_ENDPOINT');
  const r=await fetch(u,{cache:'no-store',signal:AbortSignal.timeout(15000),redirect:'error'});status=r.status;body=await r.text();
 }else{
  let data:any;const res:any={setHeader(){},status(code:number){status=code;return this;},json(d:any){data=d;}};
  await nbaSpecialistHandler()({} as any,res);
  body=JSON.stringify(data);
 }
 const completed=new Date().toISOString(),doc=JSON.parse(body);
 if(status!==200||doc?.schema!=='NBA_SPECIALIST_MARKET_ROUTER_V1'||doc.research_only!==true||doc.official_bets!==0||doc.no_ensemble_blending!==true||doc.no_automatic_model_fallback!==true)throw Error('UNTRUSTED_SPECIALIST:'+status+':'+JSON.stringify(doc?.detail??doc?.schema??'unknown').slice(0,300));
 const assignment={points:'V5',rebounds:'V3',assists:'V4',three_pointers_made:'V3'};
 if(Object.entries(assignment).some(([k,v])=>doc.market_assignments[k]!==v))throw Error('MARKET_ASSIGNMENT_CHANGED');
 const games=[];
 for(const g of doc.games){
  const tip=Date.parse(g.tipoff_utc),end=Date.parse(completed),start=Date.parse(started);
  // Only genuinely observed before tip; report horizon separately. No claim of T30
  // certification unless observation completed at or before the actual T30 cutoff.
  if(!(tip>end&&tip-end<=4*3600000))continue;
  const ranked=scored(g,'ALL');
  if(ranked.some((x:any)=>Date.parse(x.row.specialist_forecast_at_utc)>Math.min(start,tip-900000)))throw Error('POST_CUTOFF_OR_FUTURE_SOURCE');
  const owner={};
  for(const x of ranked){
   const r=x.row,k=r.specialist_model;
   owner[k]??={rows:0,fallback:0,confirmed:0,low_active:0,cdf_zero_below_dnp_mass:0,matching_conditional_reach:0};
   const c=owner[k];c.rows++;c.fallback+=Number(!x.includingDnp);c.confirmed+=Number(r.starter_evidence==='CONFIRMED_STARTER');c.low_active+=Number(r.p_active<.75);
   c.cdf_zero_below_dnp_mass+=Number(r.cdf_lattice.cdf[0]<1-r.p_active-1e-6);
   c.matching_conditional_reach+=Number(r.reach_probabilities?.whole_projection===x.whole&&Number.isFinite(r.reach_probabilities?.probability_if_playing));
  }
  games.push({game_id:g.game_id,away:g.away,home:g.home,tipoff_utc:g.tipoff_utc,observed_lead_minutes:(tip-end)/60000,observed_before_T30:tip-end>=1800000,observed_before_T15:tip-end>=900000,market_sources:g.specialist_source_asof,missing_markets:g.missing_markets,all_candidate_hash:hash(JSON.stringify(ranked)),candidate_count:ranked.length,owner,top4:ranked.slice(0,4).map((x:any)=>({player:x.row.player,player_id:x.row.player_id,market:x.row.market,model:x.row.specialist_model,target:x.whole,prob:x.prob,including_dnp:x.includingDnp,p_active:x.row.p_active,starter_evidence:x.row.starter_evidence,source_ts:x.row.specialist_forecast_at_utc}))});
 }
 const receipt={schema:'NBA_SPECIALIST_OBSERVER_V1',mode:endpoint?'DEPLOYED_ENDPOINT_OBSERVATION':'SOURCE_HANDLER_REPLAY_NOT_DEPLOYED',source_commit:process.env.GITHUB_SHA??null,started_at_utc:started,completed_at_utc:completed,ui_sha256:hash(ui),response_sha256:hash(body),http_status:status,games};
 mkdirSync('observer_output',{recursive:true});writeFileSync('observer_output/response.json',body);writeFileSync('observer_output/receipt.json',JSON.stringify(receipt,null,2));
 console.log('NBA_SPECIALIST_OBSERVER '+JSON.stringify(receipt));
}finally{unlinkSync(temp);}
