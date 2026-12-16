/** Presentation calendar only. Never substitute Eastern dates for UTC
 * source identities, strict pre-match validation or feature cutoffs. */
export const SPORTS_TIME_ZONE='America/New_York';
const dayFormatter=new Intl.DateTimeFormat('en-US',{timeZone:SPORTS_TIME_ZONE,year:'numeric',month:'2-digit',day:'2-digit'});
export function easternDay(iso:string):string{
 const d=new Date(iso);if(!Number.isFinite(d.getTime()))throw Error('INVALID_SCHEDULE_TIME');
 const parts=Object.fromEntries(dayFormatter.formatToParts(d).map(p=>[p.type,p.value]));
 return parts.year+'-'+parts.month+'-'+parts.day;
}
export const shiftCalendarDay=(day:string,n:number)=>new Date(Date.parse(day+'T00:00:00Z')+n*86400000).toISOString().slice(0,10);
export type ScheduleRange='TODAY'|'TOMORROW'|'48H'|'7D'|'ALL';
export function scheduleDisplayDay(fixtureDate:string,kickoffUtc?:string|null):string{
 return kickoffUtc&&Number.isFinite(Date.parse(kickoffUtc))?easternDay(kickoffUtc):fixtureDate;
}
export function inEasternScheduleRange(fixtureDate:string,kickoffUtc:string|null,asof:string,range:ScheduleRange):boolean{
 const today=easternDay(asof),tomorrow=shiftCalendarDay(today,1),now=Date.parse(asof);
 if(kickoffUtc){
  const t=Date.parse(kickoffUtc);if(!Number.isFinite(t)||t<=now)return false;
  if(range==='TODAY')return easternDay(kickoffUtc)===today;
  if(range==='TOMORROW')return easternDay(kickoffUtc)===tomorrow;
  return range==='ALL'||t<=now+(range==='48H'?48:168)*3600000;
 }
 // A date without a time is a source UTC calendar date, not a known
 // Eastern kickoff day. Retain future dates in broad windows only.
 if(range==='TODAY'||range==='TOMORROW')return false;
 if(fixtureDate<=asof.slice(0,10))return false;
 return range==='ALL'||fixtureDate<=shiftCalendarDay(easternDay(new Date(now+(range==='48H'?48:168)*3600000).toISOString()),1);
}
