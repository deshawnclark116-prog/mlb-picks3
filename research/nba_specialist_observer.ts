/** Read-only prospective receipt, using production server composition and exact UI selection.
 * Without an explicitly configured deployed endpoint this is SOURCE REPLAY, not
 * a certification of any user's Google AI Studio preview. */
import {readFileSync,writeFileSync,mkdirSync,unlinkSync} from 'node:fs';
import {createHash} from 'node:crypto';
const routerSource=readFileSync('server/nbaSpecialist.ts','utf8');
const diagnosticPath='server/.nbaSpecialist.observer.generated.ts';
const needle="throw Error('NBA_SPECIALIST_INVALID_OR_UNVERIFIED_SOURCE_ROW');";
if(!routerSource.includes(needle))throw Error('ROUTER_VALIDATOR_CHANGED');
const diagnosticThrow=`throw Error('NBA_SPECIALIST_INVALID_OR_UNVERIFIED_SOURCE_ROW:'+JSON.stringify({id,market,owner,source_at:source.forecast_at_utc,player_id:r.player_id,player:r.player,team_id:r.team_id,reported_status:r.reported_status,starter_evidence:r.starter_evidence,cdf_all_one:r.cdf_lattice?.cdf?.every((n:any)=>n===1),source_home_id:source.home_id,source_away_id:source.away_id,model_version:r.model_version,mean:r.mean,p_active:r.p_active,research_only:r.research_only,not_an_official_bet:r.not_an_official_bet,cdf_step:r.cdf_lattice?.step,cdf_length:r.cdf_lattice?.cdf?.length,cdf_bad:r.cdf_lattice?.cdf?.map((n:any,i:number)=>({n,i,prev:r.cdf_lattice.cdf[i-1]})).filter(({n,i,prev}:any)=>!finite(n)||n<0||n>1||(i>0&&n<prev)).slice(0,5),row_game_id:r.game_id}));`;
const shadow=process.env.NBA_QUARANTINE_SHADOW==='1';
const gate='      for(const r of selected){';
const quarantine=`      for(const r of selected){
        // Shadow-only: validated identity and explicit zero participation.
        // OUT rows cannot enter rankings. Preserve active-row guards unchanged.
        if(r.reported_status==='OUT'&&r.p_active===0&&
          String(r.game_id)===id&&(!source.home_id||!source.away_id||
          [String(source.home_id),String(source.away_id)].includes(String(r.team_id)))&&
          r.research_only===true&&r.not_an_official_bet===true){
          console.log('NBA_SHADOW_QUARANTINE '+JSON.stringify({game_id:id,market,owner,player:r.player,player_id:r.player_id,model_version:r.model_version,mean:r.mean,cdf_all_one:r.cdf_lattice?.cdf?.every((x:any)=>x===1)}));continue;
        }`;
if(shadow&&!routerSource.includes(gate))throw Error('QUARANTINE_GATE_CHANGED');
writeFileSync(diagnosticPath,(shadow?routerSource.replace(gate,quarantine):routerSource).replace(needle,diagnosticThrow));
const {nbaSpecialistHandler}=await import('../server/.nbaSpecialist.observer.generated.ts');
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
 if(endpoint&&shadow)throw Error('SHADOW_MUST_NOT_OBSERVE_DEPLOYMENT');
 if(endpoint){
  const u=new URL(endpoint);if(u.protocol!=='https:'||u.username||u.password)throw Error('UNSAFE_ENDPOINT');
  const r=await fetch(u,{cache:'no-store',signal:AbortSignal.timeout(15000),redirect:'error'});status=r.status;body=await r.text();
 }else{
  let data:any;const res:any={setHeader(){},status(code:number){status=code;return this;},json(d:any){data=d;}};
  await nbaSpecialistHandler()({} as any,res);
  body=JSON.stringify(data);
 }
 const completed=new Date().toISOString(),doc=JSON.parse(body);
 if(status!==200){
  mkdirSync('observer_output',{recursive:true});
  const fail={schema:'NBA_SPECIALIST_OBSERVER_REJECTION_V1',mode:endpoint?'DEPLOYED_ENDPOINT_OBSERVATION':shadow?'QUARANTINE_SHADOW_NOT_DEPLOYED':'SOURCE_HANDLER_REPLAY_NOT_DEPLOYED',source_commit:process.env.GITHUB_SHA??null,started_at_utc:started,completed_at_utc:completed,http_status:status,response_sha256:hash(body),error:doc};
  writeFileSync('observer_output/rejection.json',JSON.stringify(fail,null,2));writeFileSync('observer_output/response.json',body);console.log('NBA_SPECIALIST_REJECTION '+JSON.stringify(fail));
 }

 if(status!==200&&!endpoint){
  // SECOND, diagnostic-only enumeration of all rejected rows. Never certify,
  // publish, or score the resulting partial board.
  const auditPath='server/.nbaSpecialist.rejects.generated.ts';
  const errorBody=diagnosticThrow.replace("throw Error('NBA_SPECIALIST_INVALID_OR_UNVERIFIED_SOURCE_ROW:'+JSON.stringify(","console.log('NBA_INVALID_ROW '+JSON.stringify(").replace(/;$/,';continue;');
  writeFileSync(auditPath,routerSource.replace(needle,errorBody));
  try{
   const {nbaSpecialistHandler:diagnosticHandler}=await import('../server/.nbaSpecialist.rejects.generated.ts');
   const rejected:any={setHeader(){},status(_code:number){return this;},json(_data:unknown){}};
   await diagnosticHandler()({} as any,rejected);
  }finally{unlinkSync(auditPath);}
 }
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
  const pure=ranked.map((x:any)=>{
    const r=x.row,cdf=r.cdf_lattice.cdf,raw=x.whole<=cdf.length?1-cdf[x.whole-1]:0,active=r.p_active;
    const rp=r.reach_probabilities;
    let cond:number|null=null,uncond:number|null=null;
    if(r.specialist_model==='V3'){
      if(raw<=active+0.000002){uncond=raw;cond=active>0?Math.min(1,raw/active):null;}
    }else{
      cond=rp?.whole_projection===x.whole&&Number.isFinite(rp?.probability_if_playing)?rp.probability_if_playing:raw;
      if(cond!==null&&cond>=0&&cond<=1)uncond=active*cond;
    }
    return {row:r,whole:x.whole,a:x.prob,cond,uncond};
  });
  const pureOrder=(key:'cond'|'uncond')=>pure.filter((x:any)=>x[key]!==null).sort((a:any,b:any)=>b[key]-a[key]||a.row.player.localeCompare(b.row.player)||a.row.market.localeCompare(b.row.market)).slice(0,4).map((x:any)=>({player:x.row.player,player_id:x.row.player_id,market:x.row.market,model:x.row.specialist_model,target:x.whole,prob:x[key],p_active:x.row.p_active,starter_evidence:x.row.starter_evidence}));
  for(const x of ranked){
   const r=x.row,k=r.specialist_model;
   owner[k]??={rows:0,fallback:0,confirmed:0,low_active:0,cdf_zero_below_dnp_mass:0,matching_conditional_reach:0};
   const c=owner[k];c.rows++;c.fallback+=Number(!x.includingDnp);c.confirmed+=Number(r.starter_evidence==='CONFIRMED_STARTER');c.low_active+=Number(r.p_active<.75);
   c.cdf_zero_below_dnp_mass+=Number(r.cdf_lattice.cdf[0]<1-r.p_active-1e-6);
   c.matching_conditional_reach+=Number(r.reach_probabilities?.whole_projection===x.whole&&Number.isFinite(r.reach_probabilities?.probability_if_playing));
  }
  games.push({game_id:g.game_id,away:g.away,home:g.home,tipoff_utc:g.tipoff_utc,observed_lead_minutes:(tip-end)/60000,observed_before_T30:tip-end>=1800000,observed_before_T15:tip-end>=900000,market_sources:g.specialist_source_asof,missing_markets:g.missing_markets,all_candidate_hash:hash(JSON.stringify(ranked)),candidate_count:ranked.length,owner,contract_diagnostic:{unresolved_cond:pure.filter((x:any)=>x.cond===null).length,unresolved_uncond:pure.filter((x:any)=>x.uncond===null).length,Bcond:pureOrder('cond'),Buncond:pureOrder('uncond')},top4:ranked.slice(0,4).map((x:any)=>({player:x.row.player,player_id:x.row.player_id,market:x.row.market,model:x.row.specialist_model,target:x.whole,prob:x.prob,including_dnp:x.includingDnp,p_active:x.row.p_active,starter_evidence:x.row.starter_evidence,source_ts:x.row.specialist_forecast_at_utc}))});
 }
 const receipt={schema:'NBA_SPECIALIST_OBSERVER_V1',mode:endpoint?'DEPLOYED_ENDPOINT_OBSERVATION':shadow?'QUARANTINE_SHADOW_NOT_DEPLOYED':'SOURCE_HANDLER_REPLAY_NOT_DEPLOYED',source_commit:process.env.GITHUB_SHA??null,started_at_utc:started,completed_at_utc:completed,ui_sha256:hash(ui),response_sha256:hash(body),http_status:status,games};
 mkdirSync('observer_output',{recursive:true});writeFileSync('observer_output/response.json',body);writeFileSync('observer_output/receipt.json',JSON.stringify(receipt,null,2));
 console.log('NBA_SPECIALIST_OBSERVER '+JSON.stringify(receipt));
}finally{unlinkSync(temp);unlinkSync(diagnosticPath);}
