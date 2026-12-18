"""V1.5 exploratory fixed-price L2 changes; receipt-time replay, no orders."""
import argparse,json
from pathlib import Path
from collections import defaultdict
import numpy as np
import pandas as pd
from .local_book import Book,Gap,D
from .event_research import read,load,evaluate,summarize

def replay(rows):
    book=None; sid=None; clock=0; epoch=0
    for r in rows:
        clock=max(clock,int(r['recv_ns']))
        if r['kind']=='snapshot':
            book=Book(r['data']);sid=r['session'];epoch+=1;continue
        if r['kind']=='gap':book=None;continue
        if book is None or sid!=r['session']:continue
        e=r['data']; ready=book.ready
        changes=[]
        if ready:
            mid=(max(book.b)+min(book.a))/2
            for side,key,levels in [('bid','b',book.b),('ask','a',book.a)]:
                for p,q in e[key]:
                    p,q=D(p),D(q)
                    if abs(p/mid-1)<=D('.001'):
                        diff=q-levels.get(p,D(0))
                        if diff:changes.append((side,float(p),float(diff)))
        try:
            if not book.apply(e):continue
        except Gap:book=None;continue
        if ready:
            for side,p,dq in changes:yield clock,epoch,side,p,dq

def build(changes,trades,quotes):
    # Trade epochs: disconnect and ID gaps invalidate windows. No future trade matching.
    tape=[];ep=0;last=None
    for r in trades:
        e=r.get('data');t=int(r['recv_ns'])
        if not e:ep+=1;last=None; tape.append((t,ep,0.,0.,0.));continue
        if r.get('gap') or (last is not None and e['a']!=last+1):ep+=1
        last=e['a'];q=float(e['q']);tape.append((t,ep,float(e['p']),q if not e['m'] else 0.,q if e['m'] else 0.))
    c=pd.DataFrame(changes,columns=['t','epoch','side','price','dq']);tr=pd.DataFrame(tape,columns=['t','epoch','price','buy','sell'])
    if c.empty or tr.empty:return pd.DataFrame(),c
    # Same-price additions following prior received executions in previous 2s: proxy only.
    lookup={}
    for side,col in [('ask','buy'),('bid','sell')]:
        for p,g in tr[tr[col]>0].groupby('price'):
            g=g.sort_values('t');lookup[(side,p)]=(g.t.to_numpy(),np.r_[0,g[col].cumsum().to_numpy()])
    refill=np.zeros(len(c))
    for (side,p),g in c[c.dq>0].groupby(['side','price']):
        if (side,p) not in lookup:continue
        t,cs=lookup[(side,p)];x=g.t.to_numpy();a=np.searchsorted(t,x-2_000_000_000);b=np.searchsorted(t,x,side='left');refill[g.index]=np.minimum(g.dq,cs[b]-cs[a])
    c['refill_proxy']=refill;c['second']=(c.t+999999999)//1000000000
    c['add']=c.dq.clip(lower=0);c['remove']=(-c.dq).clip(lower=0)
    tr['second']=(tr.t+999999999)//1000000000
    z=quotes.copy();z['second']=(z.available_ns+999999999)//1000000000;z=z.groupby('second').last();z=z[z.index*10**9<=quotes.available_ns.max()]
    for side in ['bid','ask']:
        g=c[c.side==side].groupby('second')[['add','remove','refill_proxy']].sum()
        for col in g:z[side+'_'+col]=g[col].reindex(z.index,fill_value=0)
    g=tr.groupby('second').agg(buy=('buy','sum'),sell=('sell','sum'),te=('epoch','last'),te0=('epoch','first'))
    z=z.join(g);z['valid']=z.te.notna()&(z.te==z.te0);z['signal_ns']=z.index*10**9
    # Require observed L2 changes and trade records each second (conservative).
    ce=c.groupby('second').epoch.agg(['min','max']);z=z.join(ce);z['valid'] &= z['min'].notna()&(z['min']==z['max'])
    z['run']=(z.segment.ne(z.segment.shift())|z.te.ne(z.te.shift())|z['max'].ne(z['max'].shift())|z.index.to_series().diff().ne(1)|~z.valid|~z.valid.shift(fill_value=False)).cumsum()
    return z,c

def discover(z):
    out=[]
    for _,g in z[z.valid].groupby('run'):
        for w in (3,5,10,15,30):
            buy=g.buy.rolling(w).sum();sell=g.sell.rolling(w).sum();delta=buy-sell;move=(g.mid/g.mid.shift(w)-1)*1e4
            threshold=delta.abs().shift(1).rolling(600,min_periods=120).quantile(.95)
            for s,side,opp,ag in [(1,'bid','ask',sell),(-1,'ask','bid',buy)]:
                refill=g[side+'_refill_proxy'].rolling(w).sum();removed=g[opp+'_remove'].rolling(w).sum();added=g[opp+'_add'].rolling(w).sum()
                absorption=(delta*s<0)&(delta.abs()>=threshold)&(move.abs()<=3)&(refill>=.3*ag)&(ag>0)
                vacuum=(removed>2*added)&(removed>=removed.shift(1).rolling(600,min_periods=120).quantile(.95))&(removed>0)&(move.abs()<=3)
                for name,mask in [('absorption_proxy',absorption),('vacuum_proxy',vacuum)]:
                    last=-10**30
                    for t in g.loc[mask&~mask.shift(fill_value=False),'signal_ns']:
                        if t-last>=60e9:out.append((int(t),f'{name}_w{w}_'+('long' if s==1 else 'short'),s));last=t
    return pd.DataFrame(out,columns=['signal_ns','family','side'])

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=Path('reports/orderbook_lab/BTCUSDT'));p.add_argument('--hours',type=int,default=2);p.add_argument('--out',type=Path,default=Path('reports/orderbook_research_v15'));a=p.parse_args()
    d,paths=load(a.root,a.hours);raw=[x.with_name(x.name.replace('features-','raw-')) for x in paths];tr=[x.with_name(x.name.replace('features-','trades-')) for x in paths];z,c=build(replay(read(raw)),read(tr),d);a.out.mkdir(parents=True,exist_ok=True)
    z.to_csv(a.out/'seconds.csv',index=False);c.to_csv(a.out/'level_changes.csv',index=False)
    e=discover(z) if not z.empty else pd.DataFrame(columns=['signal_ns','family','side']);e=e[e.signal_ns<d.available_ns.max()];e.to_csv(a.out/'events.csv',index=False)
    r=evaluate(d,e,horizons=(15,30,60,120,180,300,900),latencies=(500,1000));s=summarize(r)
    if not s.empty:s['mean_stress_bps']=s.mean_net_bps-4
    s.to_csv(a.out/'summary.csv',index=False);audit=dict(changes=len(c),seconds=len(z),valid_seconds=int(z.valid.sum()) if not z.empty else 0,events=len(e),outcomes=len(r));(a.out/'audit.json').write_text(json.dumps(audit,indent=2));print(audit);print(s.to_string(index=False))
if __name__=='__main__':main()
