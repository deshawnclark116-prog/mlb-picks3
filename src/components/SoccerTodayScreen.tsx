import React,{useEffect,useState} from 'react';
import {RefreshCw,Search,SlidersHorizontal,ChevronDown,ChevronUp} from 'lucide-react';
import type {Forecast,League} from '../soccer/model';
import {SOCCER_SCHEMA} from '../soccer/model';
import {wideFixtureEligible} from '../soccer/wideKickoff';
import {SPORTS_TIME_ZONE,easternDay,scheduleDisplayDay,inEasternScheduleRange,type ScheduleRange} from '../soccer/easternSchedule';
import {frozenSoccerBoard} from '../soccer/frozenBoardAssets';
import {wideSoccerBoard,wideSoccerOriginals,wideLeagueNames,WIDE_TO_CORE} from '../soccer/wideBoardAssets';
import {supplementalUpcoming,supplementaryLeagueNames} from '../soccer/supplementalAssets';
import {verifiedSoccerFixtures} from '../soccer/espnFixtureAssets';
import {bestSoccerEvent} from '../soccer/topRanked';
import {namedSoccerOutcomes} from '../soccer/matchLabels';
import {usableEspnPlayerBoard} from '../soccer/espnPlayerBoard';
import {soccerPlayerWindow} from '../soccer/playerDisplayWindow';
import {wholeStatProjection} from '../lib/wholeStatProjection';
import {groupSoccerGameProjections,soccerTeamKey,type GameMatch,type GamePlayer,
 type SoccerGameGroup} from '../soccer/gameBoard';

// Vite resolves the independently published V2 board when it exists. The original
// remains available as a labelled fallback when the fresh source is unavailable.
const liveMoneylineModules=import.meta.glob('../../docs/soccer_moneyline_v2/board.json',{eager:true,import:'default'});
type V2Forecast=Forecast & {moneylineModelVersion?:string;moneylineCapturedAt?:string;sourceListedKickoffUtc?:string|null};
function currentMoneylineV2(asof:string):V2Forecast[]{
 const b=Object.values(liveMoneylineModules)[0] as {schema?:string;model_version?:string;generated_at_utc?:string;forecast_count?:number;forecasts?:V2Forecast[];guardrails?:{official_bets:number;calibrated:boolean}}|undefined;
 if(!b||b.schema!=='soccer-moneyline-live-v2'||b.model_version!=='SOCCER_ML_ENSEMBLE_V2'||!b.generated_at_utc||!Array.isArray(b.forecasts)||b.forecast_count!==b.forecasts.length||b.guardrails?.official_bets!==0||b.guardrails?.calibrated!==false)return [];
 const age=Date.parse(asof)-Date.parse(b.generated_at_utc);
 if(!Number.isFinite(age)||age<0||age>48*3600000)return [];
 return b.forecasts.filter(f=>f.moneylineModelVersion==='SOCCER_ML_ENSEMBLE_V2'&&f.moneylineCapturedAt===b.generated_at_utc&&wideFixtureEligible(f,asof)&&[f.probabilities.home,f.probabilities.draw,f.probabilities.away].every(v=>Number.isFinite(v)&&v>=0&&v<=1)&&Math.abs(f.probabilities.home+f.probabilities.draw+f.probabilities.away-1)<.0003);
}

type MatchDoc={schema:string;status:string;asof_calendar_day_utc:string;
 forecast_count:number;forecasts:Forecast[];guardrails:{
  official_bets:number;calibrated:boolean;verified_live_book_lines:number;
  player_prop_predictions:number}};
type Range=ScheduleRange;
const coreLeagues:League[]=['EPL','LaLiga','SerieA','Bundesliga','Ligue1'];
const wideNames=wideLeagueNames();
const leagues:League[]=[...coreLeagues,...Object.keys(wideNames),
 ...Object.keys(supplementaryLeagueNames)];
const leagueNames:Record<string,string>={EPL:'Premier League',LaLiga:'La Liga',
 SerieA:'Serie A',Bundesliga:'Bundesliga',Ligue1:'Ligue 1',
 ...wideNames,...supplementaryLeagueNames};
const pct=(x:number)=>(x*100).toFixed(1)+'%';
const matchId=(f:Forecast)=>[f.league,f.season,f.date,f.home,f.away].join('|');
const dateLabel=(s:string)=>new Intl.DateTimeFormat('en-US',{
 weekday:'short',month:'short',day:'numeric',timeZone:'UTC'
}).format(new Date(s+'T12:00:00Z'));
const kickoffLabel=(s:string)=>new Intl.DateTimeFormat('en-US',{
 weekday:'short',month:'short',day:'numeric',hour:'numeric',minute:'2-digit',
 timeZone:SPORTS_TIME_ZONE,timeZoneName:'short'
}).format(new Date(s));
function validMatches(d:unknown):d is MatchDoc {
 const x=d as MatchDoc;
 return !!x&&x.schema===SOCCER_SCHEMA&&
  x.status==='RESEARCH_ONLY_NOT_CALIBRATED_NOT_BETTABLE'&&
  Array.isArray(x.forecasts)&&x.forecast_count===x.forecasts.length&&
  x.guardrails?.official_bets===0&&x.guardrails?.calibrated===false&&
  x.guardrails?.verified_live_book_lines===0&&x.guardrails?.player_prop_predictions===0&&
  x.forecasts.every(f=>coreLeagues.includes(f.league)&&
   f.status==='RESEARCH_UNCALIBRATED_NEVER_OFFICIAL_BET'&&
   f.date>=x.asof_calendar_day_utc&&Number.isFinite(f.expectedHomeGoals)&&
   Number.isFinite(f.expectedAwayGoals)&&
   [f.probabilities.home,f.probabilities.draw,f.probabilities.away,
    f.probabilities.over25,f.probabilities.btts].every(v=>
      Number.isFinite(v)&&v>=0&&v<=1)&&
   Math.abs(f.probabilities.home+f.probabilities.draw+f.probabilities.away-1)<.0003);
}
function OutcomeRow({label,probability}:{label:string;probability:number}){
 return <div className="flex min-w-0 items-center justify-between gap-3 border-b border-white/[.06] py-2.5 last:border-b-0">
  <span className="min-w-0 break-words text-[12px] font-medium leading-snug text-slate-200">{label}</span>
  <strong className="shrink-0 text-[13px] font-extrabold tabular-nums text-white">{pct(probability)}</strong>
 </div>;
}
function PlayerRow({p}:{p:GamePlayer}){
 const f=p.forecast;
 return <article data-testid="soccer-game-player" className="rounded-xl border border-white/[.08] bg-[#1b2929] p-3">
  <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-2">
   <p className="min-w-0 break-words text-[13px] font-bold text-white">{p.playerName}</p>
   <span className="text-[10px] text-slate-400">{p.teamName}</span>
  </div>
  <div className="mt-2 grid grid-cols-2 gap-2">
   <div className="rounded-lg bg-[#11211a] p-2.5">
    <p className="text-[10px] text-slate-300">Predicted shots</p>
    <p data-testid="soccer-whole-shots" className="text-[20px] font-black tabular-nums text-[#79FF48]">{wholeStatProjection(f.predictedShots)}</p>
    <p className="text-[11px] leading-snug text-slate-200">{f.pExactRoundedShots!=null&&Number.isFinite(f.pExactRoundedShots)?pct(f.pExactRoundedShots):'Exact-count chance unavailable'}</p>
    <p className="text-[10px] text-slate-400">Chance of exactly {wholeStatProjection(f.predictedShots)} shots</p>
   </div>
   <div className="rounded-lg bg-[#11211a] p-2.5">
    <p className="text-[10px] text-slate-300">Predicted shots on target</p>
    <p data-testid="soccer-whole-sot" className="text-[20px] font-black tabular-nums text-[#79FF48]">{wholeStatProjection(f.predictedShotsOnTarget)}</p>
    <p className="text-[11px] leading-snug text-slate-200">{f.pExactRoundedSot!=null&&Number.isFinite(f.pExactRoundedSot)?pct(f.pExactRoundedSot):'Exact-count chance unavailable'}</p>
    <p className="text-[10px] text-slate-400">Chance of exactly {wholeStatProjection(f.predictedShotsOnTarget)} on target</p>
   </div>
  </div>
  <details className="mt-2 text-[10px] text-slate-500">
   <summary className="min-h-8 cursor-pointer">Original model numbers</summary>
   <p>Raw shot mean: {f.predictedShots.toFixed(2)} · Separate P({f.shotsReachCount}+ shots) {pct(f.pReachProjectedShots)}</p>
   <p>Raw shots-on-target mean: {f.predictedShotsOnTarget.toFixed(2)} · Separate P({f.sotReachCount}+ on target) {pct(f.pReachProjectedSot)}</p>
   <p>These at-least percentages do not mean exactly the displayed integer.</p>
  </details>
  <p className="mt-2 text-[11px] text-slate-400">
   Expected playing time: {wholeStatProjection(f.predictedMinutes)} minutes ·
   {p.currentEligibility==='STARTER_CONFIRMED'?' Confirmed to start':
    p.currentEligibility==='EARLY_ROSTER_ELIGIBLE'?
    ' Current squad checked · lineup unconfirmed':
    ' Current squad checked · injury and lineup status unverified'}
  </p>
 </article>;
}
function MatchCard({game,expanded,onToggle}:{
 game:SoccerGameGroup;expanded:boolean;onToggle:()=>void
}){
 const f=game.match?.forecast as V2Forecast|undefined;
 const best=f?bestSoccerEvent(f):null;
 const count=(f?5:0)+game.players.length*3;
 const detailsId='soccer-game-'+game.id.replace(/[^a-z0-9]/ig,'-');
 return <article data-testid="soccer-game-card" className="min-w-0 overflow-hidden rounded-2xl border border-white/10 bg-[#192427]">
  <button type="button" aria-expanded={expanded} aria-controls={detailsId}
   onClick={onToggle} className="w-full min-w-0 px-4 py-4 text-left active:bg-white/[.04]">
   <div className="flex items-center justify-between gap-2 text-[11px] text-slate-400">
    <span className="min-w-0 truncate">{game.league?leagueNames[game.league]:'Soccer'}</span>
    <span className="shrink-0">{game.kickoffUtc?
      kickoffLabel(game.kickoffUtc)+((game.sourceListedKickoff||game.id.startsWith('supplemental|'))?' · source-listed':''):
      dateLabel(game.fixtureDate)+' UTC date · kickoff unverified'}</span>
   </div>
   <p className="mt-3 break-words text-[15px] font-extrabold leading-snug text-white">
    {game.home} <span className="font-normal text-slate-400">vs</span> {game.away}
   </p>
   {best?<div className="mt-2 flex min-w-0 items-start justify-between gap-2">
     <span className="min-w-0 break-words text-[12px] text-slate-300">{best.label}</span>
     <strong className="shrink-0 text-[16px] font-black tabular-nums text-[#79FF48]">{pct(best.modelProbability)}</strong>
   </div>:<p className="mt-2 text-[11px] text-slate-400">
    {game.players.length?'Player forecasts available · Match outcome model not available':
    'Fixture listed · No sufficiently validated match probability'}
   </p>}
   <div className="mt-3 flex min-w-0 items-center justify-between gap-2 border-t border-white/[.08] pt-3">
    <span data-testid="soccer-game-projection-count" className="text-[11px] text-slate-300">
      {count} projections · {game.players.length} players
    </span>
    <span className="flex shrink-0 items-center gap-1 text-[11px] font-bold text-[#79FF48]">
     {expanded?'Hide':count?'View all projections':'View fixture details'}
     {expanded?<ChevronUp size={14}/>:<ChevronDown size={14}/>}
    </span>
   </div>
  </button>
  {expanded&&<div id={detailsId} data-testid="soccer-game-details" className="space-y-4 border-t border-white/10 bg-[#11191b] px-4 py-4">
    {f?<section data-testid="soccer-game-outcomes">
      <h3 className="text-[13px] font-extrabold text-white">Match predictions</h3>
      <p className="text-[10px] text-slate-400">{f.moneylineModelVersion==='SOCCER_ML_ENSEMBLE_V2'?'Moneyline: V2 three-model ensemble · Goal markets: original model':'Moneyline: original model (V2 unavailable)'}</p>
      <div className="mt-2 flex flex-wrap gap-3 rounded-lg bg-[#1b2a26] px-3 py-2 text-[12px]">
       <span className="text-slate-300">{f.home}: <strong className="text-white">{f.expectedHomeGoals.toFixed(2)} projected goals</strong></span>
       <span className="text-slate-300">{f.away}: <strong className="text-white">{f.expectedAwayGoals.toFixed(2)} projected goals</strong></span>
      </div>
      <div className="mt-1">{[
       ...namedSoccerOutcomes(f).map(o=>({label:o.label,probability:o.probability})),
       {label:'Both teams to score',probability:f.probabilities.btts},
       {label:'3 or more total goals',probability:f.probabilities.over25}
      ].sort((a,b)=>b.probability-a.probability).map(o=>
       <OutcomeRow key={o.label} label={o.label} probability={o.probability}/>)}</div>
    </section>:<p className="rounded-lg bg-white/[.04] px-3 py-2 text-[11px] text-slate-300">
      This match has no validated outcome forecast. Public fixture times may be unconfirmed, and no win or goal percentages have been invented.
    </p>}
    {game.players.length>0?<section data-testid="soccer-game-player-props">
      <h3 className="mb-2 text-[13px] font-extrabold text-white">Player projections ({game.players.length})</h3>
      <div className="space-y-2">
       {game.players.map(p=><PlayerRow key={p.id} p={p}/>)}
      </div>
     </section>:<p className="rounded-lg bg-white/[.04] px-3 py-2 text-[11px] text-slate-400">
      No eligible player-stat projections in the selected pregame window.
    </p>}
    <p className="text-[10px] leading-relaxed text-slate-500">
      All probabilities are uncalibrated model research, not demonstrated hit rates or official picks.
      Early player projections reflect a checked current squad, not a confirmed starting XI. No sportsbook line is required.
    </p>
  </div>}
 </article>;
}
export default function SoccerTodayScreen(){
 const [doc,setDoc]=useState<MatchDoc|null>(null);
 // Do not render archived player names before current eligibility has been checked.
 const [players,setPlayers]=useState<GamePlayer[]>([]);
 const [playerVerificationUnavailable,setPlayerVerificationUnavailable]=useState(false);
 const [loading,setLoading]=useState(false);
 const [range,setRange]=useState<Range>('48H');
 const [league,setLeague]=useState<League|'ALL'>('ALL');
 const [search,setSearch]=useState('');
 const [filters,setFilters]=useState(false);
 const [limit,setLimit]=useState(12);
 const [expanded,setExpanded]=useState<string|null>(null);
 const [asof,setAsof]=useState(()=>new Date().toISOString());
 const today=easternDay(asof);
 async function refresh(){
  setLoading(true);
  // Saved first-seen forecasts are RESEARCH ARCHIVE, not current availability.
  // Never fall back to raw archived player names when verification fails.
  setPlayers([]);
  const playerTask=(async()=>{
   try{
    const r=await fetch('/api/soccer-player-espn-board',{cache:'no-store'});
    if(!r.ok)throw Error('Live eligibility feed unavailable');
    const verified=usableEspnPlayerBoard(await r.json(),new Date().toISOString());
    setPlayers(verified.map(x=>({
     id:x.id,gameId:x.gameId,league:x.league,playerId:x.playerId,
     teamId:x.teamId,
     playerName:x.playerName,teamName:x.teamName,opponent:x.opponent,
     fixtureDate:x.fixtureDate,kickoffUtc:x.kickoffUtc,
     currentEligibility:x.currentEligibility,
     source:'ESPN_COMPLETED_MATCH_ROSTERS',forecast:x.forecast
    })));
    setPlayerVerificationUnavailable(verified.length===0);
   }catch{
    setPlayers([]);setPlayerVerificationUnavailable(true);
   }
  })();
  try{
   const r=await fetch('/api/soccer-research',{cache:'no-store'});
   const raw:unknown=await r.json();
   if(!r.ok||!validMatches(raw))throw Error('Invalid match feed');
   setDoc(raw);
  }catch{setDoc(null);}
  finally{setLoading(false);setAsof(new Date().toISOString());}
  await playerTask;
 }
 useEffect(()=>{void refresh();},[]);
 const archived=frozenSoccerBoard(asof);
 const wide=wideSoccerBoard(asof);
 const matches=new Map<string,GameMatch>();
 for(const o of archived)matches.set(matchId(o.forecast),{
  id:o.id,forecast:o.forecast,origin:'FROZEN'});
 // Keep the established five-league original model and verified ESPN
 // fixtures untouched. Add all other valid leagues from immutable originals
 // first, then source-verified current research if no original exists.
 for(const f of wideSoccerOriginals(asof)){
  if(WIDE_TO_CORE[f.league])continue;
  const key=matchId(f);
  if(!matches.has(key))matches.set(key,{id:key,forecast:f,origin:'FROZEN'});
 }
 for(const f of wide.forecasts){
  if(WIDE_TO_CORE[f.league]||!wideFixtureEligible(f,asof))continue;
  const key=matchId(f);
  if(!matches.has(key))matches.set(key,{id:key,forecast:f,origin:'LIVE'});
 }
 for(const f of doc?.forecasts??[]){
  if(f.date>=today&&!matches.has(matchId(f)))matches.set(matchId(f),{
   id:matchId(f),forecast:f,origin:'LIVE'});
 }
 // V2 takes priority for exact source identities, including mapped core leagues.
 // Do not attach probabilities to a reversed or ambiguous fixture.
 for(const f of currentMoneylineV2(asof)){
  const league=WIDE_TO_CORE[f.league]??f.league;
  const mapped={...f,league};
  const same=[...matches].filter(([,m])=>m.forecast.league===league&&m.forecast.date===f.date&&soccerTeamKey(m.forecast.home)===soccerTeamKey(f.home)&&soccerTeamKey(m.forecast.away)===soccerTeamKey(f.away));
  if(same.length>1)continue;
  const key=same[0]?.[0]??matchId(mapped);
  if(same.length===1){
   const old=same[0][1];
   matches.set(key,{...old,origin:'LIVE',forecast:{...old.forecast,probabilities:{...old.forecast.probabilities,home:f.probabilities.home,draw:f.probabilities.draw,away:f.probabilities.away},mostLikely:f.mostLikely,moneylineModelVersion:f.moneylineModelVersion,moneylineCapturedAt:f.moneylineCapturedAt,sourceListedKickoffUtc:f.sourceListedKickoffUtc} as V2Forecast});
  }else matches.set(key,{id:key,forecast:mapped,origin:'LIVE'});
 }
 const dateMatches=[...matches.values()].filter(m=>m.forecast.date>=today);
 const eligiblePlayers=soccerPlayerWindow(players,asof,range==='48H'||range==='TODAY'||range==='TOMORROW'?'48H':'7D');
 const verifiedFixtures=verifiedSoccerFixtures(asof);
 const grouped=groupSoccerGameProjections(dateMatches,eligiblePlayers,asof,verifiedFixtures);
 // Date-only source fixture identities are useful, but their local kickoff
 // text is NOT a UTC timestamp. Never manufacture an exact kickoff.
 for(const g of grouped){
  const f=g.match?.forecast as V2Forecast|undefined;
  if(!g.kickoffUtc&&f?.sourceListedKickoffUtc&&wideFixtureEligible(f,asof)){
   g.kickoffUtc=f.sourceListedKickoffUtc;g.sourceListedKickoff=true;
  }
 }
 const present=new Set(grouped.map(g=>[
  g.league,g.fixtureDate,g.home,g.away].join('|')));
 for(const f of wide.fixtures){
  if(WIDE_TO_CORE[f.league]||!wideFixtureEligible(f,asof))continue;
  const key=[f.league,f.date,f.home,f.away].join('|');
  if(present.has(key))continue;
  present.add(key);
  grouped.push({id:'wide-fixture|'+key,fixtureDate:f.date,
   league:f.league,home:f.home,away:f.away,kickoffUtc:f.sourceListedKickoffUtc??null,
   sourceListedKickoff:!!f.sourceListedKickoffUtc,match:null,players:[]});
 }
 // Supplements carry a source-listed UTC kickoff. Show these near-term
 // games ahead of date-only fixtures, which must not imply an exact time.
 for(const f of supplementalUpcoming(asof)){
  const id='supplemental|'+f.id;
  if(grouped.some(g=>g.id===id))continue;
  grouped.push({id,fixtureDate:f.date,league:f.league,home:f.home,
    away:f.away,kickoffUtc:f.kickoffUtc,match:null,players:[]});
 }
 // Retain the established model-first mobile ordering within each day.
 // A partial extra-source fixture must not displace a game with a genuine
 // original match projection from the first visible cards.
 // Keep genuine model predictions visible before fixture-only discovery
 // cards. Users can select a specific competition to inspect those fixtures.
 grouped.sort((a,b)=>Number(!!b.match)-Number(!!a.match)||
  scheduleDisplayDay(a.fixtureDate,a.kickoffUtc).localeCompare(scheduleDisplayDay(b.fixtureDate,b.kickoffUtc))||
  (a.kickoffUtc??'9999').localeCompare(b.kickoffUtc??'9999')||
  (a.league??'').localeCompare(b.league??'')||a.home.localeCompare(b.home));
 const q=search.trim().toLowerCase();
 const filtered=grouped.filter(g=>
  inEasternScheduleRange(g.fixtureDate,g.kickoffUtc,asof,range)&&
  (league==='ALL'||g.league===league)&&
  (!q||[g.home,g.away,g.league?leagueNames[g.league]:'',...g.players.map(p=>p.playerName)]
    .some(s=>s.toLowerCase().includes(q))));
 const reset=()=>{setExpanded(null);setLimit(12);};
 return <div id="soccer-projections-screen"
   className="h-full min-h-0 min-w-0 overflow-y-auto overscroll-y-contain bg-[#0b1215] px-4 pb-24 pt-4 text-slate-100 [scrollbar-width:none]">
  <div className="mb-4 flex items-center justify-between gap-3">
   <div className="min-w-0">
    <p className="text-[10px] font-bold uppercase tracking-[.15em] text-[#79FF48]">Soccer · All available projections · Eastern Time</p>
    <h1 className="mt-1 text-[24px] font-black tracking-tight text-white">Games</h1>
   </div>
   <button type="button" aria-label="Refresh soccer forecasts" onClick={()=>void refresh()} disabled={loading}
    className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-white/10 bg-[#1c272a] text-[#79FF48] disabled:opacity-50">
    <RefreshCw size={19} className={loading?'animate-spin':''}/>
   </button>
  </div>
  <div role="group" aria-label="Soccer game schedule range" className="mb-3 flex gap-1 rounded-xl bg-[#1a2528] p-1">
   {([['TODAY','Today'],['TOMORROW','Tomorrow'],['48H','48 hours'],['7D','7 days'],['ALL','All']] as const)
    .map(([id,label])=><button key={id} type="button" aria-pressed={range===id}
     onClick={()=>{setRange(id);reset();}}
     className={'min-h-11 min-w-0 flex-1 rounded-lg px-1 text-[11px] font-bold '+
       (range===id?'bg-[#79FF48] text-[#122016]':'text-slate-300')}>
       {label}
    </button>)}
  </div>
  {(range==='TODAY'||range==='TOMORROW')&&<p className="mb-3 text-[11px] text-slate-400">Eastern calendar day. Matches without a usable kickoff are listed in the extended views.</p>}
  <div className="mb-3 rounded-xl border border-white/10 bg-[#182225] px-3 py-2">
   <label className="block text-[11px] text-slate-300">Competition
    <select aria-label="Soccer competition" value={league}
     onChange={e=>{setLeague(e.target.value as League|'ALL');reset();}}
     className="mt-1 min-h-11 w-full rounded-lg border border-white/10 bg-[#101719] px-3 text-[12px] text-white">
     <option value="ALL">All available leagues and competitions</option>
     {leagues.map(l=><option key={l} value={l}>{leagueNames[l]??l}</option>)}
    </select>
   </label>
  </div>
  <div className="mb-3 flex items-center justify-between gap-3">
   <p className="text-[11px] text-slate-400">{filtered.length} listed fixtures · Tap one to see every available projection</p>
   <button type="button" aria-expanded={filters} onClick={()=>setFilters(x=>!x)}
    className="flex min-h-10 shrink-0 items-center gap-1 rounded-lg border border-white/10 bg-[#1b2529] px-3 text-[11px] font-bold">
    <SlidersHorizontal size={14}/> Filters {filters?<ChevronUp size={14}/>:<ChevronDown size={14}/>}
   </button>
  </div>
  {filters&&<div className="mb-3 space-y-3 rounded-xl border border-white/10 bg-[#182225] p-3">
   <label className="block text-[11px] text-slate-300">Search teams or players
    <div className="mt-2 flex items-center gap-2 rounded-lg bg-black/20 px-3">
     <Search size={15} className="text-slate-400"/>
     <input type="search" aria-label="Search soccer teams or players" value={search}
      onChange={e=>{setSearch(e.target.value);reset();}}
      placeholder="Team or player name" className="h-10 w-full min-w-0 bg-transparent text-[12px] text-white outline-none"/>
    </div>
   </label>
  </div>}
  {playerVerificationUnavailable&&<p data-testid="soccer-player-eligibility-notice"
    className="mb-3 rounded-lg border border-white/10 bg-[#1a2528] p-3 text-[11px] text-slate-300">
    Player statistics are hidden where current squad, injury or starting-lineup
    eligibility cannot be verified. Match forecasts remain available.
   </p>}
  <section data-testid="soccer-games-board" className="space-y-2.5">
   {filtered.slice(0,limit).map(g=><MatchCard key={g.id} game={g}
    expanded={expanded===g.id} onToggle={()=>setExpanded(x=>x===g.id?null:g.id)}/>)}
   {filtered.length>limit&&<button type="button" onClick={()=>setLimit(n=>n+12)}
    className="min-h-11 w-full rounded-xl bg-[#23362c] text-[12px] font-bold text-[#79FF48]">
     Show 12 more games ({filtered.length-limit} remaining)
   </button>}
  </section>
  {filtered.length===0&&<div className="mt-3 rounded-xl border border-white/10 bg-[#192326] p-5">
   <p className="text-[13px] font-semibold">{loading?'Loading forecasts…':'No game forecasts in this window'}</p>
   <p className="mt-2 text-[12px] text-slate-400">Try seven days or reset filters. Games without reliable player or match data are not invented.</p>
   <button type="button" onClick={()=>{setRange('7D');setSearch('');setLeague('ALL');reset();}}
    className="mt-3 min-h-10 rounded-lg bg-[#79FF48] px-4 text-xs font-bold text-[#122016]">Show next 7 days</button>
  </div>}
  <p className="mt-4 text-[10px] leading-relaxed text-slate-500">
   The original five leagues retain verified ESPN kickoffs when available.
   Wider-source fixtures may have dates only. Five additional competitions use
   a rate-limited public provider that can return only the next game, so this is
   not a complete sportsbook fixture list. Its kickoff times are source-listed,
   not independently confirmed. All probability projections are research only,
   and unsupported games receive no invented probabilities.
  </p>
 </div>;
}
