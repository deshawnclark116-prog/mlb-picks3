import {AlertTriangle,ArrowUpRight,CheckCircle2,Clock,RefreshCw,ShieldCheck} from "lucide-react";
import type {GradingHealthState} from "../grading/useGradingHealth";
import {healthAlertCount} from "../grading/health";

const format=(n:number|null)=>n===null?"—":n.toLocaleString("en-US");
const date=(s:string)=>new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",month:"short",day:"numeric",year:"numeric",hour:"numeric",minute:"2-digit",timeZoneName:"short"}).format(new Date(s));

export default function GradingHealthPanel({state}:{state:GradingHealthState}) {
  const {data,stale,error,source,loading,refresh}=state;
  const critical=data.sports.filter(s=>s.severity==="critical").length;
  const sorted=[...data.sports].sort((a,b)=>Number(b.severity==="critical")-Number(a.severity==="critical"));
  return <section id="grading-health" aria-labelledby="grading-health-heading" className="space-y-4 rounded-2xl border border-white/10 bg-[#11191b] p-4 sm:p-6">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        <div className="flex items-center gap-2 text-amber-300"><ShieldCheck size={18}/><span className="text-xs font-bold tracking-wide">SHADOW AUDIT · PRODUCTION HOLD</span></div>
        <h2 id="grading-health-heading" className="mt-2 text-2xl font-black tracking-tight text-white">Grading health</h2>
        <p className="mt-1 text-xs text-gray-400">Evidence published {date(data.published_at_utc)}</p>
      </div>
      <button type="button" disabled={loading} onClick={()=>void refresh()} className="flex min-h-10 items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-3 text-xs font-bold text-gray-200" aria-label="Refresh grading evidence">
        <RefreshCw size={16} className={loading?"animate-spin":""}/> Refresh
      </button>
    </div>
    <div className="grid grid-cols-2 gap-3">
      <div className="rounded-xl border border-rose-500/30 bg-rose-950/25 p-3">
        <div className="text-xs font-semibold text-rose-200">Critical review items</div><div className="mt-1 text-3xl font-black tabular-nums text-white">{critical}</div>
      </div>
      <div className="rounded-xl border border-white/10 bg-[#1b2528] p-3">
        <div className="text-xs font-semibold text-gray-300">Sports requiring review</div><div className="mt-1 text-3xl font-black tabular-nums text-white">{healthAlertCount(data)}<span className="text-sm text-gray-400"> / 7</span></div>
      </div>
    </div>
    <div role="status" className="flex gap-2 rounded-xl border border-amber-500/20 bg-amber-950/20 p-3 text-xs leading-relaxed text-amber-100">
      <AlertTriangle size={17} className="mt-0.5 shrink-0"/>
      <div>{error??(stale?"Evidence is stale; current grading health is unknown.":source==="remote"?"Published audit snapshot loaded.":"Showing bundled audit evidence.")} {data.publisher==="MANUAL_AUDIT"?"Updates are manually published for now. ":""}{data.watchdog_delivery==="NOT_CONNECTED"?"Automatic grading alert delivery is not connected.":""}</div>
    </div>
    <div className="grid gap-3 sm:grid-cols-2">
      {sorted.map(s=><article key={s.sport} className="min-w-0 rounded-xl border border-white/10 bg-[#192326] p-4">
        <div className="flex items-center justify-between gap-2"><h3 className="text-lg font-black text-white">{s.sport}</h3>
          <span className={"rounded-full px-2 py-1 text-[10px] font-bold "+(s.severity==="critical"?"bg-rose-500/15 text-rose-300":s.severity==="warning"?"bg-amber-500/15 text-amber-200":"bg-emerald-500/15 text-emerald-300")}>{s.severity==="critical"?"CRITICAL":s.severity==="warning"?"REVIEW":"HEALTHY"}</span>
        </div>
        <p className="mt-1 text-xs leading-relaxed text-gray-400">{s.scope}</p>
        <dl className="mt-3 grid grid-cols-2 gap-2">
          {[["Verified",s.verified],["Provisional",s.provisional],["Unresolved",s.unresolved],["Legacy graded",s.legacy_graded]].map(([name,value])=><div key={String(name)} className="rounded-lg bg-[#101719] p-2.5">
            <dt className="text-[10px] text-gray-400">{name}</dt><dd className="mt-0.5 text-xl font-bold tabular-nums text-white">{format(value as number|null)}</dd>
          </div>)}
        </dl>
        <p className="mt-3 text-xs leading-relaxed text-gray-300">{s.detail}</p>
        <p className="mt-2 text-xs font-semibold leading-relaxed text-amber-200">{s.action}</p>
        <a href={s.evidence_url} target="_blank" rel="noreferrer" className="mt-3 inline-flex items-center gap-1 text-xs font-bold text-[#79FF48]">Audit evidence <ArrowUpRight size={13}/></a>
      </article>)}
    </div>
    <p className="text-xs leading-relaxed text-gray-400">Counts are scoped per sport and can include multiple forecast horizons. Do not combine historical, provisional, and verified outcomes. A dash means not established.</p>
    <div className="rounded-xl border border-white/10 bg-[#192326] p-4">
      <h3 className="mb-3 text-sm font-bold text-white">Deployment checks</h3>
      {data.checks.map(c=><div key={c.label} className="flex items-start gap-2 border-t border-white/10 py-3 first:border-t-0">
        {c.status==="PASS"?<CheckCircle2 size={17} className="shrink-0 text-emerald-400"/>:<Clock size={17} className="shrink-0 text-amber-300"/>}
        <div className="min-w-0 flex-1"><div className="text-sm font-semibold text-white">{c.label}</div><div className="text-xs leading-relaxed text-gray-400">{c.detail}</div></div>
        <a href={c.url} target="_blank" rel="noreferrer" aria-label={"Evidence for "+c.label} className="shrink-0 text-gray-400"><ArrowUpRight size={16}/></a>
      </div>)}
    </div>
  </section>;
}
