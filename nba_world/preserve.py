"""Persist exact pretip research forecasts in a versioned, append-only ledger.

No outcomes or model parameters are written into this ledger. The artifact
SHA256 is checked before bytes are copied, and an existing archive is never
overwritten. The workflow is scoped to the isolated research branch.
"""
import argparse,hashlib,json,os
from pathlib import Path
from nba_world.data import stamp
from nba_world.multi_grade import SOURCES,load
RUNS={"box":46171567847,"direct":46172117518,"injury":46173338702}
def preserve(root,dest):
    root=Path(root);dest=Path(dest);docs=load(root);result={}
    for model,(name,expected) in SOURCES.items():
        raw=(root/name).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=expected:raise ValueError("artifact changed")
        doc=json.loads(raw)
        if str(doc.get("run_id"))!=str(RUNS[model]):raise ValueError("run identity mismatch "+model)
        ids=sorted(docs[model])
        if not ids:raise ValueError("empty archive")
        filename=dest/name;filename.parent.mkdir(parents=True,exist_ok=True)
        if filename.exists():
            if filename.read_bytes()!=raw:raise ValueError("archive collision "+name)
        else:
            with filename.open("xb") as f:f.write(raw)
        result[model]={"run_id":RUNS[model],"file":name,"sha256":expected,"bytes":len(raw),"games":ids,
            "rows":sum(len(g["rows"]) for g in docs[model].values()),
            "earliest_freeze":min(g["forecast_at_utc"] for g in docs[model].values()),
            "latest_freeze":max(g["forecast_at_utc"] for g in docs[model].values()),
            "forecast_commit":doc.get("git_commit")}
    manifest={"schema":"NBA_WORLD_IMMUTABLE_FIRST_SLATE_V1","sources":result}
    m=dest/"manifest.json";raw=(json.dumps(manifest,indent=2,sort_keys=True)+"\n").encode()
    if m.exists():
        if m.read_bytes()!=raw:raise ValueError("manifest collision")
    else:
        with m.open("xb") as f:f.write(raw)
    load(dest)
    return manifest
def main():
    a=argparse.ArgumentParser();a.add_argument("--root",required=True);a.add_argument("--dest",required=True);p=a.parse_args()
    result=preserve(p.root,p.dest)
    print("IMMUTABLE_ARCHIVE",json.dumps(result),flush=True)
if __name__=="__main__":main()
