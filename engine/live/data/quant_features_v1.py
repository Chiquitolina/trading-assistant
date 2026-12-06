"""Universal Quant Features V1: offline causal features for contiguous 24/7 bars.
All timestamps are exclusive UTC closes. No fills or network calls.
"""
from dataclasses import dataclass
import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from engine.live.data.rsi_pump_divergence_v2 import STEP, valid_ohlcv

VERSION='UQ_FEATURES_V1'
METHODS={'M0':('move_pct',(2.,5.,10.)), 'M1':('impulse_atr',(5.,10.,20.)),
         'M2':('impulse_percentile',(95.,97.5,99.)), 'M3':('impulse_robust_z',(2.,3.,5.)),
         'M4':('impulse_rv',(2.,3.,5.))}
HORIZONS=(5,15,30,60)
STAGES=('FORMATION','CONFIRM_1','CONFIRM_2','REJECTION')
VARIANTS=('BASE','GEO','MOMENTUM','VOLUME')
@dataclass(frozen=True)
class Config:
    window_min:int=60
    atr_period:int=14
    rv_period:int=30
    min_cal:int=500
    rsi_extreme:float=85.
    delta:float=3.
    dip:float=3.
    min_gap:int=2
    max_gap:int=20
    def __post_init__(self):
        if not (self.window_min>=15 and self.atr_period>=2 and self.rv_period>=2 and self.min_cal>=100 and 50<=self.rsi_extreme<=100 and self.delta>0 and self.dip>0 and 2<=self.min_gap<=self.max_gap<=20): raise ValueError('invalid config')

def lag(x,n):
    out=np.full(len(x),np.nan);out[n:]=x[:-n] if n else x
    return out

def divide(a,b):
    a,b=np.broadcast_arrays(a,b); out=np.full(a.shape,np.nan);np.divide(a,b,out=out,where=np.isfinite(a)&np.isfinite(b)&(b>0));return out

def wilder_atr(b,ok,p):
    prev=lag(b[:,3],1);tr=np.maximum(b[:,1]-b[:,2],np.maximum(abs(b[:,1]-prev),abs(b[:,2]-prev)))
    tr[~ok|~np.r_[False,ok[:-1]]|~np.isfinite(prev)]=np.nan
    out=np.full(len(b),np.nan); count=0;v=0.
    for i,x in enumerate(tr):
        if not np.isfinite(x):count=0;v=0.;continue
        if count<p:
            count+=1;v+=x
            if count==p:v/=p;out[i]=v
        else:v=(v*(p-1)+x)/p;out[i]=v
    return out

def empirical(values,reference,min_n):
    """Frozen empirical CDF, conservative strict-below ties; MAD robust z."""
    ref=np.sort(np.asarray(reference)[np.isfinite(reference)]);x=np.asarray(values)
    rank=np.full(x.shape,np.nan); z=rank.copy();mask=np.isfinite(x)
    if len(ref)>=min_n:
        rank[mask]=100*np.searchsorted(ref,x[mask],side='left')/len(ref)
        med=np.median(ref);mad=np.median(abs(ref-med))
        if mad>0:z[mask]=(x[mask]-med)/(1.4826*mad)
    return rank,z,len(ref)

class Features:
    def __init__(self,b,ends,tf,start,cal_end,cfg=Config()):
        self.b=np.array(b,copy=True);self.ends=np.array(ends,copy=True);self.tf=tf;self.cfg=cfg
        if b.ndim!=2 or b.shape[1]!=7 or len(b)!=len(ends) or tf not in (1,3,5,15) or np.any(np.diff(ends)!=tf*STEP):raise ValueError('requires aligned contiguous 24/7 time index, missing bars as NaN')
        self.n=len(b); self.ok=valid_ohlcv(b); self.rsi=b[:,6];self.r_ok=self.ok&np.isfinite(self.rsi)&(self.rsi>=0)&(self.rsi<=100)
        self.cal=(ends>start)&(ends<=cal_end);self.calibration_rows={};self.atr=wilder_atr(b,self.ok,cfg.atr_period)
        with np.errstate(divide='ignore',invalid='ignore'):
            c=np.where(self.ok,b[:,3],np.nan); ret=np.log(c/lag(c,1))
        self.sigma=pd.Series(ret).rolling(cfg.rv_period,min_periods=cfg.rv_period).std(ddof=0).to_numpy()
        q=np.where(self.ok,b[:,5],np.nan)
        self.vol_rel=divide(q,pd.Series(q).shift(1).rolling(20,min_periods=20).mean().to_numpy())
        slots=((ends-1)//(tf*STEP))%(1440//tf);self.vol_slot=np.full(self.n,np.nan);self.vol_slot_n=np.zeros(self.n,int)
        for slot in np.unique(slots):
            m=slots==slot;ref=q[m&self.cal];ref=ref[np.isfinite(ref)];self.vol_slot_n[m]=len(ref)
            if len(ref)>=5 and np.median(ref)>0:self.vol_slot[m]=q[m]/np.median(ref)
        # Select ordered base strictly before anchor. No same-candle order assumption.
        self.window=max(1,cfg.window_min//tf);self.bases={}
        for direction,col,sign in [('SHORT',2,1),('LONG',1,-1)]:
            idx=np.full(self.n,-1,int);w=self.window
            if self.n>w:
                a=sliding_window_view(np.where(self.ok,b[:,col]*sign,np.inf),w)[:-1]
                good=np.isfinite(a).all(axis=1);k=np.argmin(a,axis=1);i=np.arange(w,self.n);idx[i[good]]=i[good]-w+k[good]
            self.bases[direction]=idx
        self.bad=np.r_[0,np.cumsum(~self.ok)]

    def impulse(self,direction,gap):
        """Same definition on calibration and events: base preceding anchor by window,
        endpoint at anchor+gap. gap=0 is standalone ordered impulse at each close.
        ATR and realized volatility are frozen BEFORE the selected base candle.
        """
        n=self.n;b=self.b;sign=1 if direction=='SHORT' else -1;col=1 if sign==1 else 2;base_col=2 if sign==1 else 1
        anchor=np.arange(n)-gap; bi=np.full(n,-1,int);good=anchor>=0;bi[good]=self.bases[direction][anchor[good]]
        good=(bi>=0)&self.ok; ix=np.flatnonzero(good);good[ix]&=(self.bad[ix+1]-self.bad[bi[ix]]==0)
        idx=np.flatnonzero(good);base=np.full(n,np.nan);base[idx]=b[bi[idx],base_col];end=b[:,col];move=sign*(end-base);move[~good|(move<=0)]=np.nan
        a=np.full(n,np.nan);s=a.copy();past=idx[bi[idx]>0];a[past]=self.atr[bi[past]-1];s[past]=self.sigma[bi[past]-1]
        dur=np.arange(n)-bi+1; pct=100*divide(move,base)
        with np.errstate(divide='ignore',invalid='ignore'): logmove=sign*np.log(end/base)
        rv=divide(np.where(np.isfinite(move),logmove,np.nan),s*np.sqrt(dur))
        rank,z,count=empirical(pct,pct[self.cal],self.cfg.min_cal)
        ref=pct[self.cal & np.isfinite(pct)];self.calibration_rows[(direction,gap)]=dict(direction=direction,tf=self.tf,gap_bars=gap,cal_n=count,median_pct=float(np.median(ref)) if count else None,mad_pct=float(np.median(abs(ref-np.median(ref)))) if count else None,p95_pct=float(np.quantile(ref,.95)) if count>=self.cfg.min_cal else None,p99_pct=float(np.quantile(ref,.99)) if count>=self.cfg.min_cal else None)
        return dict(base_i=bi,base_price=base,base_atr=a,move_pct=pct,impulse_atr=divide(move,a),impulse_percentile=rank,impulse_robust_z=z,impulse_rv=rv,cal_n=count,duration_bars=dur)

    def pairs(self,direction,eval_start,eval_end):
        """All structural pairs without a positive fixed pump/height gate.
        Each profile subsequently selects its first qualifying pair per H1.
        This is a NEW population, not an exact replacement of legacy state machine.
        """
        b=self.b;r=self.rsi;ok=self.r_ok;sign=1 if direction=='SHORT' else -1
        sr=r if sign==1 else 100-r;hi=b[:,1] if sign==1 else -b[:,2];lo=b[:,2] if sign==1 else -b[:,1]
        piv=np.zeros(self.n,bool);piv[1:-1]=ok[:-2]&ok[1:-1]&ok[2:]&(sr[1:-1]>=sr[:-2])&(sr[1:-1]>sr[2:])&(sr[1:-1]>=self.cfg.rsi_extreme)
        out=[]; cfg=self.cfg
        for gap in range(cfg.min_gap,cfg.max_gap+1):
            if self.n<=gap+1:continue
            j=np.flatnonzero(piv);j=j[(j+gap<self.n)&(j>=1)];i=j+gap
            keep=(self.ends[i]>eval_start)&(self.ends[i]<=eval_end)&ok[i]&(hi[i]>hi[j])&(sr[j]-sr[i]>=cfg.delta)&(sr[i]>=sr[i-1]);j=j[keep];i=i[keep]
            if not len(i):continue
            windows=sliding_window_view(ok,gap+2)[j-1].all(axis=1)
            mid=np.arange(1,gap)[None,:]+j[:,None]
            keep=windows&(sr[j]-sr[mid].min(axis=1)>=cfg.dip)&(hi[i]>hi[mid].max(axis=1));i=i[keep];j=j[keep]
            if not len(i):continue
            f=self.impulse(direction,gap)
            for k,h1 in zip(i,j):
                if not np.isfinite(f['move_pct'][k]):continue
                base=int(f['base_i'][k]);a=f['base_atr'][k];v=h1+1+int(np.argmin(lo[h1+1:k]));height=hi[k]-hi[h1];first=hi[h1]-sign*f['base_price'][k];second=hi[k]-lo[v]
                speed1=first/(h1-base+1);speed2=second/(k-v+1)
                row={key:float(val[k]) for key,val in f.items() if key not in ('cal_n','base_i','duration_bars')}
                row.update(direction=direction,tf=self.tf,anchor_ms=int(self.ends[h1]),h2_ms=int(self.ends[k]),base_ms=int(self.ends[base]),valley_ms=int(self.ends[v]),h1_price=float(sign*hi[h1]),h2_price=float(sign*hi[k]),rsi_h1=float(r[h1]),rsi_h2=float(r[k]),delta_rsi=float(sr[h1]-sr[k]),rsi_dip=float(sr[h1]-sr[h1+1:k].min()),gap_bars=int(gap),duration_bars=int(f['duration_bars'][k]),cal_n=int(f['cal_n']),extension_pct=float(100*height/abs(hi[h1])),height_atr=float(height/a) if a>0 else np.nan,first_impulse_atr=float(first/a) if a>0 else np.nan,second_impulse_atr=float(second/a) if a>0 else np.nan,pullback_ratio=float((hi[h1]-lo[v])/first) if first>0 else np.nan,speed1_atr_bar=float(speed1/a) if a>0 else np.nan,speed2_atr_bar=float(speed2/a) if a>0 else np.nan,speed_ratio=float(speed2/speed1) if speed1>0 else np.nan,acceleration_atr_bar=float((speed2-speed1)/a) if a>0 else np.nan,volume_rel20=float(self.vol_rel[k]),volume_slot_rel=float(self.vol_slot[k]),volume_slot_n=int(self.vol_slot_n[k]),rsi_extreme=float(sr[h1]))
                pair=f'{direction}:{self.tf}:{self.ends[h1]}:{self.ends[k]}'
                def emit(stage,t):
                    if self.ends[t]<=eval_end:out.append(dict(row,pair_id=pair,stage=stage,close_ms=int(self.ends[t])))
                emit('FORMATION',k);rejected=False
                for age in range(1,6):
                    t=k+age
                    if t>=self.n or self.ends[t]>eval_end:break
                    if not ok[t]:emit('GAP',t);break
                    if age<=2 and hi[t]>=hi[k]:emit('INVALIDATED',t);break
                    if age==1:emit('CONFIRM_1',t)
                    if age==2:emit('CONFIRM_2',t)
                    if not rejected and sign*b[t,3]<lo[k]:emit('REJECTION',t);rejected=True
        return pd.DataFrame(out)

    def impulses(self,direction,eval_start,eval_end):
        f=self.impulse(direction,0);out=[];evalmask=(self.ends>eval_start)&(self.ends<=eval_end)
        for method,(key,thresholds) in METHODS.items():
            for threshold in thresholds:
                hit=np.isfinite(f[key])&(f[key]>=threshold);cross=hit&~np.r_[False,hit[:-1]]
                for i in np.flatnonzero(cross&evalmask):
                    if not np.isfinite(f['move_pct'][i]):continue
                    # Frozen percentile calibration only becomes available after eval_start.
                    # Do not synthesize a crossing merely at the split boundary.
                    if i==0 or not np.isfinite(f[key][i-1]):continue
                    out.append(dict(direction=direction,tf=self.tf,stage='IMPULSE',method=method,threshold=threshold,close_ms=int(self.ends[i]),anchor_ms=int(self.ends[i]),base_ms=int(self.ends[f['base_i'][i]]),cal_n=f['cal_n'],**{k:float(v[i]) for k,v in f.items() if k not in ('cal_n','base_i')}))
        return pd.DataFrame(out)

def select_pairs(e,method,threshold,variant):
    if e.empty:return e.copy()
    f=e[e.stage=='FORMATION'];key=METHODS[method][0];m=f[key].ge(threshold)
    if variant=='GEO':m &= f.height_atr.ge(.5)&f.pullback_ratio.ge(.15)
    elif variant=='MOMENTUM':m &= f.speed_ratio.le(.8)
    elif variant=='VOLUME':m &= f.volume_slot_rel.ge(1.5)
    elif variant!='BASE':raise ValueError('variant')
    # Selection uses formation only, never future confirmation or POST. First pair per H1.
    f=f[m].sort_values(['close_ms','pair_id']).drop_duplicates('anchor_ms',keep='first')
    return e[e.pair_id.isin(f.pair_id)&e.stage.isin(STAGES)]
