"""1h-only extension. Inherits frozen V1 pair, impulse and selection logic.
No modifications to V1 or recovery modules. UTC exclusive closes.
"""
from dataclasses import dataclass
import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from engine.live.data.rsi_pump_divergence_v2 import STEP, valid_ohlcv
from engine.live.data.quant_features_v1 import (Config as BaseConfig, Features as BaseFeatures, METHODS, VARIANTS, STAGES, select_pairs, wilder_atr, lag, divide)
VERSION='UQ_FEATURES_HTF_V1'
HORIZONS=(60,240,480,1440)
@dataclass(frozen=True)
class Config(BaseConfig):
    window_min:int=1440
    min_cal:int=100

class Features(BaseFeatures):
    def __init__(self,b,ends,tf,start,cal_end,cfg=Config()):
        if cfg.window_min < 120 or cfg.window_min % 60: raise ValueError("HTF window must be a multiple of 60 minutes, at least 2h")
        self.b=np.array(b,copy=True);self.ends=np.array(ends,copy=True);self.tf=tf;self.cfg=cfg
        if b.ndim!=2 or b.shape[1]!=7 or len(b)!=len(ends) or tf != 60 or np.any(np.diff(ends)!=tf*STEP):raise ValueError('requires aligned contiguous 24/7 time index, missing bars as NaN')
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

