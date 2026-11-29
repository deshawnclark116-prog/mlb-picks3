import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import type {Request,Response} from 'express';
import {usableEspnPlayerBoard} from '../src/soccer/espnPlayerBoard';
import {SOCCER_BOARD_PUBLISHED_URL,soccerEspnPlayerBoardHandler} from '../server/soccerEspnBoard';
const now='2026-11-01T10:00:00.000Z';
const item={id:'a1',gameId:'401',league:'eng.1',kickoffUtc:'2026-11-01T21:00:00.000Z',
 fixtureDate:'2026-11-01',capturedAtUtc:'2026-11-01T09:00:00.000Z',
 source:'ESPN_COMPLETED_MATCH_ROSTERS',status:'EARLY_PREGAME_RESEARCH_UNCALIBRATED',
 playerId:'123',playerName:'Real Example',teamId:'363',teamName:'Chelsea',opponent:'Arsenal',
 evidenceGames:8,lineupsVerified:false,injuriesVerified:false,
 currentEligibility:'EARLY_ROSTER_ELIGIBLE',
 forecast:{playerId:'123',fixtureDate:'2026-11-01',
  status:'RESEARCH_ONLY_NO_CALIBRATED_PROBABILITIES_NO_OFFICIAL_PICKS',
  predictedMinutes:72,predictedShots:2.6,predictedShotsOnTarget:1.2,
  shotsReachCount:3,sotReachCount:2,pReachProjectedShots:.45,pReachProjectedSot:.31}};
const snapshot=(items:unknown[])=>({schema:'soccer-espn-rolling-player-board-v1',
 generatedAtUtc:'2026-11-01T09:00:00.000Z',
 liveEligibilityCheckedAtUtc:'2026-11-01T09:50:00.000Z',
 status:'CURRENT_ELIGIBILITY_FILTERED',
 officialPicks:0,items});
test('static real first-seen player board displays projections before same-day kickoff',()=>{
 const r=usableEspnPlayerBoard(snapshot([item]),now);
 assert.equal(r.length,1);assert.equal(r[0].forecast.shotsReachCount,3);
 assert.equal(r[0].forecast.predictedMinutes,72);
});
test('reject future snapshots, already-started games, invented injury clearance',()=>{
 assert.equal(usableEspnPlayerBoard(snapshot([item]),'2026-11-01T08:00:00.000Z').length,0);
 assert.equal(usableEspnPlayerBoard(snapshot([item]),'2026-11-01T21:00:01.000Z').length,0);
 assert.equal(usableEspnPlayerBoard(snapshot([{...item,injuriesVerified:true}]),now).length,0);
 assert.equal(usableEspnPlayerBoard(snapshot([{...item,forecast:{...item.forecast,shotsReachCount:1}}]),now).length,0);
 assert.throws(()=>usableEspnPlayerBoard(snapshot([item,item]),now),/DUPLICATE/);
});


test('raw frozen history and stale eligibility cannot be surfaced as current picks',()=>{
 const raw={...snapshot([item])};
 delete (raw as {liveEligibilityCheckedAtUtc?:string}).liveEligibilityCheckedAtUtc;
 assert.equal(usableEspnPlayerBoard(raw,now).length,0);
 assert.equal(usableEspnPlayerBoard(snapshot([{...item,currentEligibility:undefined}]),now).length,0);
 assert.equal(usableEspnPlayerBoard(snapshot([item]),'2026-11-01T10:10:01.000Z').length,0);
 assert.equal(usableEspnPlayerBoard(snapshot([{...item,
  currentEligibility:'STARTER_CONFIRMED'}]),now).length,1);
});

function mockRes(){
 let statusCode=200;let body:any=null;
 const res={
  setHeader(){return res;},
  status(n:number){statusCode=n;return res;},
  json(x:any){body=x;return res;}
 } as unknown as Response;
 return {res,result:()=>({statusCode,body})};
}

test('soccerEspnPlayerBoardHandler recovers from published GitHub board when local snapshot is stale',async()=>{
 const dir=mkdtempSync(join(tmpdir(),'soccer-board-'));
 try{
  const localPath=join(dir,'board.json');
  writeFileSync(localPath,JSON.stringify({
   schema:'soccer-espn-rolling-player-board-v1',
   generatedAtUtc:'2026-10-20T00:00:00.000Z',
   officialPicks:0,items:[]
  }));
  const freshBoard={
   schema:'soccer-espn-rolling-player-board-v1',
   generatedAtUtc:'2026-11-01T09:00:00.000Z',
   officialPicks:0,
   items:[{...item,injuriesVerified:false}]
  };
  const fetcher=(async(url:string)=>{
   if(url.startsWith(SOCCER_BOARD_PUBLISHED_URL))return Response.json(freshBoard);
   if(url.endsWith('/roster'))return Response.json({
    team:{id:'363'},
    athletes:Array.from({length:16},(_,i)=>({id:i===0?'123':String(500+i),displayName:'P'+i}))
   });
   if(url.endsWith('/injuries'))return Response.json({injuries:[]});
   return new Response('unexpected',{status:404});
  }) as unknown as typeof fetch;
  const handler=soccerEspnPlayerBoardHandler(()=>new Date(now),fetcher,localPath);
  const {res,result}=mockRes();
  await handler({} as Request,res);
  const {statusCode,body}=result();
  assert.equal(statusCode,200);
  assert.equal(body.status,'CURRENT_ELIGIBILITY_FILTERED');
  assert.equal(body.items.length,1);
  assert.equal(body.items[0].currentEligibility,'EARLY_ROSTER_ELIGIBLE');
 }finally{rmSync(dir,{recursive:true,force:true});}
});

test('soccerEspnPlayerBoardHandler still fails closed when both local and published boards are stale',async()=>{
 const dir=mkdtempSync(join(tmpdir(),'soccer-board-stale-'));
 const origError=console.error;
 console.error=()=>{};
 try{
  const localPath=join(dir,'board.json');
  const stale={
   schema:'soccer-espn-rolling-player-board-v1',
   generatedAtUtc:'2026-10-20T00:00:00.000Z',
   officialPicks:0,items:[]
  };
  writeFileSync(localPath,JSON.stringify(stale));
  const fetcher=(async()=>Response.json(stale)) as unknown as typeof fetch;
  const handler=soccerEspnPlayerBoardHandler(()=>new Date(now),fetcher,localPath);
  const {res,result}=mockRes();
  await handler({} as Request,res);
  const {statusCode,body}=result();
  assert.equal(statusCode,503);
  assert.equal(body.status,'LIVE_ELIGIBILITY_UNAVAILABLE');
  assert.deepEqual(body.items,[]);
 }finally{
  console.error=origError;
  rmSync(dir,{recursive:true,force:true});
 }
});

