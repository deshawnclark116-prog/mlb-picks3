import test from "node:test";
import assert from "node:assert/strict";
import {initialGradingHealth,parseGradingHealth,isAuditedSnapshotStale,healthAlertCount} from "../src/grading/health.ts";
test("all seven sports and honest shadow mode",()=>{
  assert.equal(initialGradingHealth.mode,"SHADOW");
  assert.equal(initialGradingHealth.watchdog_delivery,"NOT_CONNECTED");
  assert.equal(healthAlertCount(initialGradingHealth),7);
  assert.equal(initialGradingHealth.sports[0].verified,632);
});
test("stale evidence cannot be presented as fresh",()=>{
  const t=Date.parse(initialGradingHealth.published_at_utc);
  assert.equal(isAuditedSnapshotStale(initialGradingHealth,t+60_000),false);
  assert.equal(isAuditedSnapshotStale(initialGradingHealth,t+13*60*60*1000),true);
});
test("invalid, missing, duplicate and external link rejected",()=>{
  const copy=()=>structuredClone(initialGradingHealth);
  const bad=copy();bad.sports.pop();assert.throws(()=>parseGradingHealth(bad));
  const dup=copy();dup.sports[1]=dup.sports[0];assert.throws(()=>parseGradingHealth(dup));
  const neg=copy();neg.sports[0].verified=-1;assert.throws(()=>parseGradingHealth(neg));
  const url=copy();url.sports[0].evidence_url="javascript:alert(1)";assert.throws(()=>parseGradingHealth(url));
});
