/** Open-matchday DATA_DICTIONARY.md documents UTC dates and fixed UTC+1
 * clock values. These are source-listed, not independently verified.
 * A 90-minute margin protects against the documented one-hour clock skew.
 * Reject ambiguous midnight rollover and never infer a missing time. */
export const WIDE_KICKOFF_BUFFER_MS=90*60*1000;
export function sourceListedKickoff(date:string,time?:string):string|null{
 if(!time||!/^([01]\d|2[0-3]):[0-5]\d$/.test(time))return null;
 const t=Date.parse(date+'T'+time+':00+01:00');
 if(!Number.isFinite(t))return null;
 const iso=new Date(t).toISOString();
 return iso.slice(0,10)===date?iso:null;
}
export type WideScheduled={date:string;sourceListedKickoffUtc?:string|null};
export function wideFixtureEligible(f:WideScheduled,asof:string):boolean{
 const now=Date.parse(asof);if(!Number.isFinite(now)||f.date<asof.slice(0,10))return false;
 if(f.sourceListedKickoffUtc){
  const t=Date.parse(f.sourceListedKickoffUtc);
  return Number.isFinite(t)&&new Date(t).toISOString().slice(0,10)===f.date&&t-now>WIDE_KICKOFF_BUFFER_MS;
 }
 return f.date>asof.slice(0,10);
}
