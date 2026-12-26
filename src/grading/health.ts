import initial from "./initial-health.json";

export const healthUrl = "https://raw.githubusercontent.com/deshawnclark116-prog/mlb-picks2/state/grading-health-shadow/docs/grading_health/status.json";
export const sportNames = ["NFL","NHL","CBB","CFB","NBA","Soccer","Tennis"] as const;
export type Severity = "critical"|"warning"|"healthy";
type SportName = typeof sportNames[number];
export interface SportHealth {
  sport:SportName; severity:Severity; scope:string;
  verified:number|null; provisional:number|null; unresolved:number|null; legacy_graded:number|null;
  detail:string; action:string; evidence_url:string;
}
export interface GradingHealth {
  schema:"prop-edge-grading-health-v1"; published_at_utc:string;
  mode:"SHADOW"; publisher:"MANUAL_AUDIT"|"WATCHDOG_SHADOW";
  watchdog_delivery:"NOT_CONNECTED"|"SHADOW_CONNECTED";
  sports:SportHealth[];
  checks:{label:string;status:"PASS"|"BLOCKED"|"PENDING";detail:string;url:string}[];
}
const text = (v:unknown):v is string => typeof v==="string"&&v.trim().length>0;
const count=(v:unknown)=>v===null||Number.isInteger(v)&&Number(v)>=0;
function evidence(v:unknown) {
  if(!text(v))return false;
  try {
    const u=new URL(v);
    return u.protocol==="https:"&&u.hostname==="github.com"&&/^\/deshawnclark116-prog\/mlb-picks[23]\/(pull\/\d+|actions\/runs\/\d+)$/.test(u.pathname);
  } catch {return false;}
}
export function parseGradingHealth(input:unknown):GradingHealth {
  if(!input||typeof input!=="object")throw new Error("Missing grading snapshot");
  const x=input as GradingHealth;
  if(x.schema!=="prop-edge-grading-health-v1"||x.mode!=="SHADOW"||
    !["MANUAL_AUDIT","WATCHDOG_SHADOW"].includes(x.publisher)||
    !["NOT_CONNECTED","SHADOW_CONNECTED"].includes(x.watchdog_delivery)||
    !text(x.published_at_utc)||!x.published_at_utc.endsWith("Z")||!Number.isFinite(Date.parse(x.published_at_utc)))
    throw new Error("Invalid grading snapshot metadata");
  if(!Array.isArray(x.sports)||x.sports.length!==sportNames.length||
    new Set(x.sports.map(s=>s?.sport)).size!==sportNames.length||
    !x.sports.every(s=>s&&sportNames.includes(s.sport)&&["critical","warning","healthy"].includes(s.severity)&&
      [s.scope,s.detail,s.action].every(text)&&[s.verified,s.provisional,s.unresolved,s.legacy_graded].every(count)&&evidence(s.evidence_url)))
    throw new Error("Invalid sport coverage");
  if(!Array.isArray(x.checks)||!x.checks.every(c=>c&&text(c.label)&&text(c.detail)&&["PASS","BLOCKED","PENDING"].includes(c.status)&&evidence(c.url)))
    throw new Error("Invalid health check");
  return x;
}
export const initialGradingHealth=parseGradingHealth(initial);
export function isAuditedSnapshotStale(data:GradingHealth, now=Date.now()) {
  const age=now-Date.parse(data.published_at_utc);
  return age< -5*60*1000 || age>12*60*60*1000;
}
export function healthAlertCount(data:GradingHealth) {
  return data.sports.filter(s=>s.severity!=="healthy").length;
}
