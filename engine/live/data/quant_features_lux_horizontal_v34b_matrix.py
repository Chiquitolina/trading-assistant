import numpy as np
from numba import njit, prange
@njit
def sim(t,s,ex,r,slots,lev,compound):
    cash=1000.; peak=1000.; dd=0.; gain=0.; loss=0.; n=0; k=0
    if len(t)==0:return np.nan,np.nan,np.nan,0.
    for i in range(len(r)):
        if not np.isfinite(r[i]) or 1+r[i]*lev/100<=0:return np.nan,np.nan,np.nan,0.
    active=np.zeros(10,np.bool_); end=np.zeros(10,np.int64); sy=np.zeros(10,np.int64); margin=np.zeros(10); rr=np.zeros(10)
    for i in range(len(t)+1):
        stamp=t[i] if i<len(t) else 9223372036854775807
        while True:
            due=9223372036854775807
            for j in range(slots):
                if active[j] and end[j]<=stamp and end[j]<due: due=end[j]
            if due==9223372036854775807:break
            for j in range(slots):
                if active[j] and end[j]==due:
                    pnl=margin[j]*rr[j]*lev/100; cash+=margin[j]+pnl
                    if pnl>0:gain+=pnl
                    else:loss-=pnl
                    active[j]=False;k-=1
            eq=cash
            for j in range(slots):
                if active[j]:eq+=margin[j]
            peak=max(peak,eq);dd=min(dd,100*(eq/peak-1))
        if i==len(t):break
        if k>=slots:continue
        same=False;eq=cash;free=-1
        for j in range(slots):
            if active[j]:
                eq+=margin[j]
                if sy[j]==s[i]:same=True
            elif free<0:free=j
        if same or cash<=0:continue
        m=min(cash,(eq if compound else 1000.)/slots)
        if m<=0:continue
        if 1+r[i]*lev/100<=0:return np.nan,np.nan,np.nan,float(n)
        cash-=m;active[free]=True;end[free]=ex[i];sy[free]=s[i];margin[free]=m;rr[free]=r[i];k+=1;n+=1
    return 100*(cash/1000-1),dd,gain/loss if loss>0 else np.inf if gain>0 else np.nan,float(n)

@njit(parallel=True)
def fixed_batch(t,s,ex,r,slots,lev,compound):
    out=np.empty((2,r.shape[1],4),np.float64)
    for i in prange(r.shape[1]):
        for a in range(2):
            x=sim(t,s,ex[:,i],r[a,i,:],slots,lev,compound)
            for j in range(4):out[a,i,j]=x[j]
    return out

@njit(parallel=True)
def full_batch(t,s,ex,r):
    out=np.empty((2,r.shape[1],10,10,4),np.float64)
    for i in prange(r.shape[1]):
        for a in range(2):
            for slot in range(1,11):
                for lev in range(1,11):
                    x=sim(t,s,ex[:,i],r[a,i,:],slot,lev,True)
                    for j in range(4):out[a,i,slot-1,lev-1,j]=x[j]
    return out
