import {useCallback,useEffect,useRef,useState} from "react";
import {healthUrl,initialGradingHealth,parseGradingHealth,isAuditedSnapshotStale} from "./health";

export function useGradingHealth() {
  const [data,setData]=useState(initialGradingHealth);
  const [source,setSource]=useState<"bundled"|"remote">("bundled");
  const [error,setError]=useState<string|null>(null);
  const [loading,setLoading]=useState(false);
  const [now,setNow]=useState(Date.now());
  const last=useRef(initialGradingHealth);
  const controller=useRef<AbortController|null>(null);
  const refresh=useCallback(async()=>{
    controller.current?.abort();
    const ctl=new AbortController();controller.current=ctl;
    setLoading(true);setNow(Date.now());
    const timer=setTimeout(()=>ctl.abort(),10_000);
    try {
      const r=await fetch(healthUrl+"?t="+Date.now(),{cache:"no-store",signal:ctl.signal});
      if(!r.ok)throw new Error("Snapshot HTTP "+r.status);
      const next=parseGradingHealth(await r.json());
      if(Date.parse(next.published_at_utc)<Date.parse(last.current.published_at_utc))
        throw new Error("Remote snapshot is older than saved evidence");
      if(controller.current!==ctl)return;
      last.current=next;setData(next);setSource("remote");setError(null);
    } catch {
      if(controller.current===ctl)setError("Unable to refresh grading evidence. Showing the last available snapshot.");
    } finally {
      clearTimeout(timer);if(controller.current===ctl)setLoading(false);
    }
  },[]);
  useEffect(()=>{
    void refresh();
    const timer=setInterval(()=>void refresh(),60_000);
    return()=>{clearInterval(timer);controller.current?.abort();controller.current=null;};
  },[refresh]);
  return {data,source,error,loading,refresh,stale:isAuditedSnapshotStale(data,now)};
}
export type GradingHealthState=ReturnType<typeof useGradingHealth>;
