"""Exploratory sampled-bin interactions, receipt-time only."""
from collections import defaultdict
import pandas as pd
COLS=['signal_ns','family','side','price','episode','stage','qty','executed','refill']
def detect(frames,tape,gaps,bin_usd=2,min_qty=10,min_age=10,approach_bps=3,min_exec=1,refill_ratio=.3,window=15):
    states={}; out=[]; prev=None; j=0; serial=0; gs=iter(sorted(gaps)); gap=next(gs,None)
    trades=list(tape.sort_values('ns').itertuples(index=False))
    for t,mid,levels in frames:
        reset=prev is None or t-prev>2e9
        while gap is not None and gap<=t:
            if prev is None or gap>prev:reset=True
            gap=next(gs,None)
        if reset:states.clear()
        ex=defaultdict(float)
        while j<len(trades) and trades[j].ns<=t:
            r=trades[j];j+=1
            if not reset and r.ns>prev:ex[('bid' if r.delta<0 else 'ask',round(r.price/bin_usd)*bin_usd)]+=abs(r.delta)
        active={}
        for key in set(states)|{('bid' if p<mid else 'ask',p) for p,q in levels.items() if q>=min_qty and abs(p-mid)>bin_usd/2}:
            side,p=key; sign=1 if side=='bid' else -1; dist=sign*(mid-p)/mid*1e4; q=levels.get(p,0); s=states.get(key)
            def emit(stage,family='',direction=sign):
                out.append((t,family,direction,p,s['id'],stage,q,s['ex'],s['refill']))
            if s is None:
                if q<min_qty or dist<=0:continue
                serial+=1;s=dict(id=serial,start=t,qty=q,peak=q,stage=0,touch=None,ex=0.,refill=0.,reacted=False,away=False,abs=False,last_ex=None)
                emit('DETECTED')
            if dist< -bin_usd/mid*1e4 or q<min_qty:
                # Missing bin is not proof of cancellation; require observed crossing and prior approach.
                if s['stage']>=2 and dist< -bin_usd/mid*1e4 and q<=s['peak']*.3:emit('BREAK_PROXY','vacuum_break',-sign)
                continue
            if s['stage']==0 and t-s['start']>=min_age*1e9:s['stage']=1;emit('PERSISTENT')
            if s['stage']==1 and dist<=approach_bps:s['stage']=2;emit('APPROACH')
            amount=ex[key]
            if s['stage']>=2 and amount>0 and dist<=approach_bps:
                if s['reacted'] and s['away']:
                    emit('RETEST','liquidity_retest');s['away']=False;s['reacted']=False;s['touch']=None;s['ex']=0.;s['refill']=0.;s['abs']=False
                if s['touch'] is None or t-s['touch']>window*1e9:
                    s['touch']=t;s['ex']=0.;s['refill']=0.;s['abs']=False;emit('TOUCH')
                s['ex']+=amount;s['refill']+=min(amount,max(0,q-s['qty']));s['last_ex']=t
                if not s['abs'] and s['ex']>=min_exec and s['refill']>=refill_ratio*s['ex']:
                    s['abs']=True;emit('ABSORPTION_PROXY','absorption_reversal')
            if s['abs'] and not s['reacted'] and s['touch'] is not None and t-s['touch']<=window*1e9 and dist>=approach_bps+2:
                s['reacted']=True;s['away']=True;emit('REACTION')
            s['qty']=q;s['peak']=max(q,s['peak']);active[key]=s
        states=active;prev=t
    return pd.DataFrame(out,columns=COLS).sort_values('signal_ns')
