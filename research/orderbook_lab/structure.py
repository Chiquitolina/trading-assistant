"""Sampled price-bin persistence; not individual order lifetime."""
import pandas as pd
from collections import defaultdict

def track(frames,tape,gaps,bin_usd,min_qty=10,min_age=10):
    states={}; records=[]; events=[]; prev=None; j=0
    trades=list(tape.sort_values('ns').itertuples(index=False)); gs=iter(sorted(gaps)); g=next(gs,None)
    for t,mid,levels in frames:
        reset=prev is None or t-prev>2e9
        while g is not None and g<=t:
            if prev is None or g>prev: reset=True
            g=next(gs,None)
        if reset: states.clear()
        executed=defaultdict(float)
        while j<len(trades) and trades[j].ns<=t:
            r=trades[j];j+=1
            if not reset and r.ns>prev:
                executed[('bid' if r.delta<0 else 'ask',round(r.price/bin_usd)*bin_usd)]+=abs(r.delta)
        active={}
        for p,q in levels.items():
            if q<min_qty or abs(p-mid)<=bin_usd/2: continue
            side='bid' if p<mid else 'ask'; key=(side,p)
            s=states.get(key)
            if s is None: s=dict(start=t,initial=q,qty=q,executed=0.,refill=0.,count=0,credit=0.,stage=0)
            else:
                ex=executed[key];s['executed']+=ex
                # Same sample interval only; no reuse of execution credit.
                refill=min(max(q-s['qty'],0),ex);s['refill']+=refill;s['count']+=int(refill>0)
            s['qty']=q;age=(t-s['start'])/1e9
            stage=0 if age<min_age else 1 if s['executed']<1 else 2 if s['refill']<.3 else 3
            if stage>s['stage']:
                events.append(dict(ns=t,side=side,price=p,stage=stage,age=age,executed=s['executed'],refill=s['refill']))
            s['stage']=stage;active[key]=s
            if stage: records.append(dict(ns=t,side=side,price=p,qty=q,age=age,initial=s['initial'],executed=s['executed'],refill=s['refill'],count=s['count'],stage=stage))
        states=active;prev=t
    return pd.DataFrame(records),pd.DataFrame(events)
