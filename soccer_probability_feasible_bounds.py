"""Read-only missing-outcome sensitivity on the existing frozen 3-way ledger."""
from collections import Counter
import json, math
from pathlib import Path

def baseline(h,a):
    def mass(x):
        if not math.isfinite(x) or x<=0: raise ValueError("invalid baseline rate")
        v=[math.exp(-x)]
        for i in range(1,14): v.append(v[-1]*x/i)
        z=sum(v);return [x/z for x in v]
    out=[0.,0.,0.]
    for i,x in enumerate(mass(h)):
        for j,y in enumerate(mass(a)):
            out[0 if i>j else 1 if i==j else 2]+=x*y
    return [math.floor(x*10000+.5)/10000 for x in out]

def losses(p,b):
    if any(not math.isfinite(x) or not 0<=x<=1 for x in p+b) or any(abs(sum(x)-1)>.0003 for x in (p,b)):
        raise ValueError("invalid probabilities")
    return [sum((x-(j==k))**2-(y-(j==k))**2 for j,(x,y) in enumerate(zip(p,b))) for k in range(3)]

def audit(root):
    status=json.loads((root/'status.json').read_text())
    originals={p.stem:json.loads(p.read_text()) for p in (root/'originals').glob('*.json')}
    grades={p.stem:json.loads(p.read_text()) for p in (root/'grades').glob('*.json')}
    if not set(grades)<=set(originals) or len(originals)!=status['originallyFrozen'] or len(grades)!=status['graded']:
        raise ValueError("snapshot counts or grade keys mismatch")
    low=high=observed=0.
    missing=Counter(); total=Counter(); dates=Counter(); state=Counter()
    for key,o in originals.items():
        f=o['forecast']; league=f['league'];total[league]+=1
        if o['id']!=key or o['schema']!='soccer-wide-original-v1' or o['captured_at_utc'][:10]>=f['date']:
            raise ValueError("original identity or timestamp invalid")
        p=[f['probabilities'][x] for x in ['home','draw','away']]
        b=baseline(f['baselineHomeGoals'],f['baselineAwayGoals'])
        ds=losses(p,b)
        if key in grades:
            g=grades[key]
            if g['id']!=key or g['original_captured_at_utc']!=o['captured_at_utc'] or g['league']!=league or g['date']!=f['date']:
                raise ValueError("grade identity mismatch")
            h,a=g['final_home_goals'],g['final_away_goals']
            k=0 if h>a else 1 if h==a else 2
            diff=g['model_three_way_brier']-g['baseline_three_way_brier']
            if abs(ds[k]-diff)>1e-9: raise ValueError("probability replay differs from frozen grade")
            observed+=diff
        else:
            low+=min(ds);high+=max(ds);missing[league]+=1;dates[f['date']]+=1
            state['future_or_today' if f['date']>=status['asofDateUTC'] else 'past_date_ungraded']+=1
    n=len(originals);m=len(grades)
    assert sum(missing.values())+m==n
    return {'originals':n,'graded':m,'missing':n-m,'complete_case_difference':observed/m,
        'probability_feasible_lower':(observed+low)/n,'probability_feasible_upper':(observed+high)/n,
        'missing_date_status':dict(state),'missing_dates':dict(sorted(dates.items())),
        'missing_leagues':[{'league':l,'missing':v,'total':total[l]} for l,v in missing.most_common()],
        'baseline_provenance':'Derived from original frozen baseline expected goals using the exact production 13-goal normalized Poisson and four-decimal rounding; verified against every saved grade.',
        'promotion':False}
if __name__=='__main__':
    print(json.dumps(audit(Path('docs/soccer_wide')),indent=2))
