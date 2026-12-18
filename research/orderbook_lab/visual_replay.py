"""Bounded receipt-time L2 replay; no forward filling across gaps."""
import gzip,json
from collections import defaultdict,deque
import numpy as np
import pandas as pd
from .local_book import Book,Gap,D

def rows(paths):
    for p in paths:
        try:
            with gzip.open(p,'rt') as f:
                for line in f:
                    try: yield json.loads(line)
                    except json.JSONDecodeError: break
        except (EOFError,OSError): continue

def reconstruct(raw,trades,start,end,step=1,bin_usd=2,band_bps=15):
    # Only retain trades in requested window plus refill warmup.
    tape=[]
    for r in trades:
        t=r['recv_ns'];e=r.get('data')
        if start-2e9<=t<=end:tape.append((t,r,e))
    tape.sort(key=lambda x:x[0]); j=0; credits=defaultdict(deque); last=None
    book=None;sid=None;clock=0; lastbin=None; frames=[]; metrics=defaultdict(lambda:np.zeros(6)); prints=[]; gaps=[]
    interval=int(step*1e9)
    for r in raw:
        clock=max(clock,int(r['recv_ns']))
        if clock>end:break
        while j<len(tape) and tape[j][0]<clock:
            t,tr,e=tape[j];j+=1
            if not e or tr.get('gap') or (last is not None and e['a']!=last+1):
                credits.clear();last=None;gaps.append(t)
            if not e:continue
            last=e['a'];side='bid' if e['m'] else 'ask';q=float(e['q']);p=D(e['p']);credits[(side,p)].append([t,q]);
            if t>=start:prints.append((t,float(p),-q if e['m'] else q))
        if r['kind']=='snapshot':book=Book(r['data']);sid=r['session'];credits.clear();continue
        if r['kind']=='gap':book=None;credits.clear();gaps.append(clock);continue
        if book is None or sid!=r['session']:continue
        e=r['data']; changes=[]
        if book.ready:
            mid=(max(book.b)+min(book.a))/2
            for side,key,levels in [('bid','b',book.b),('ask','a',book.a)]:
                for p,q in e[key]:
                    p,q=D(p),D(q);dq=float(q-levels.get(p,D(0)))
                    if abs(float(p/mid-1))*1e4<=band_bps and dq:changes.append((side,p,dq))
        try:
            if not book.apply(e):continue
        except Gap:book=None;credits.clear();gaps.append(clock);continue
        if clock<start:continue
        b=(clock//interval+1)*interval
        for side,p,dq in changes:
            k=0 if side=='bid' else 3; m=metrics[b];m[k]+=max(dq,0);m[k+1]+=max(-dq,0)
            if dq>0:
                c=credits.get((side,p));remaining=dq
                if c:
                    while c and c[0][0]<clock-2e9:c.popleft()
                    while c and remaining>0:
                        used=min(remaining,c[0][1]);remaining-=used;c[0][1]-=used;m[k+2]+=used
                        if c[0][1]<=1e-12:c.popleft()
        # Sample first observed book per bin, timestamp is actual receipt, not bin start.
        if b!=lastbin:
            lastbin=b;bp=max(book.b);ap=min(book.a);mid=float((bp+ap)/2); levels=defaultdict(float)
            for side in (book.b,book.a):
                for p,q in side.items():
                    if abs(float(p)/mid-1)*1e4<=band_bps:levels[round(float(p)/bin_usd)*bin_usd]+=float(q)
            frames.append((clock,mid,levels))
    return frames,pd.DataFrame(prints,columns=['ns','price','delta']),metrics,gaps
