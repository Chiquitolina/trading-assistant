"""Independent offline BTC native horizontal research. UTC exclusive candle closes."""
import argparse, hashlib, json, math
from pathlib import Path
import numpy as np
import pandas as pd

MIN=60_000
COLS=['close_ms','open','high','low','close','volume','quote_volume']
WINDOWS=(15,30,60,120,240,360,720,1440,2880)
# First pilot uses 24h memory, limited by the recovered warmup.
TOL=.001; TTL=1440; WARM=1440
RULES=('ALL_BREAK','B_MICRO','COMP_15','COMP_30','COMP_60','COMP_120','B_COMP_120','PRESSURE','ALL_DEFENSE','SWEEP','EFFORT_PROXY','EXHAUSTION_PROXY','RECLAIM','ALL_CONTACT')
VERSION='UQ_LUX_MICRO_V1_PILOT01'
def sha(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
def ms(s):
    t=pd.Timestamp(s); return int((t.tz_localize('UTC') if t.tzinfo is None else t.tz_convert('UTC')).timestamp()*1000)
def utc(t):return pd.to_datetime(t,unit='ms',utc=True).isoformat()
def validate(b):
    b=b[COLS].copy(); a=b.to_numpy(dtype=float)
    if not np.isfinite(a).all() or (a[:,0]%MIN).any() or (np.diff(a[:,0])<=0).any():raise ValueError('Invalid/duplicate/nonmonotonic 1m timestamp or missing data')
    if (a[:,1:5]<=0).any() or (a[:,5:]<0).any() or (a[:,2]<np.max(a[:,[1,3,4]],axis=1)).any() or (a[:,3]>np.min(a[:,[1,2,4]],axis=1)).any():raise ValueError('Invalid OHLCV')
    b.close_ms=b.close_ms.astype('int64');return b

def load_npz(path,symbol='BTCUSDT'):
    p=Path(path); meta=json.loads(p.with_suffix('.json').read_text())
    if meta['symbol']!=symbol or meta['sha256']!=sha(p):raise ValueError('NPZ hash or identity mismatch')
    with np.load(p,allow_pickle=False) as f:a=f['values'];o=int(f['origin_ms'])
    if a.ndim!=2 or a.shape[1]!=7 or o%MIN or a.dtype!=np.float64:raise ValueError('Unexpected RSI V351 schema')
    valid=np.isfinite(a[:,:6]).all(axis=1)
    if np.any(~valid & np.isfinite(a[:,:6]).any(axis=1)):raise ValueError('Partially invalid OHLCV')
    b=pd.DataFrame(a[valid,:6],columns=COLS[1:]);b.insert(0,'close_ms',o+(np.flatnonzero(valid)+1)*MIN)
    return validate(b),dict(path=str(p),sha256=sha(p),metadata_sha256=sha(p.with_suffix('.json')),origin_ms=o,grid_rows=len(a),valid_rows=len(b),source=meta.get('source','RSI_V351_BINANCE_USDM'))

def merge(frames):
    if not frames:return pd.DataFrame(columns=COLS)
    b=pd.concat(frames,ignore_index=True).drop_duplicates();b=b.sort_values('close_ms').reset_index(drop=True)
    return validate(b)

def aggregate(b,tf):
    b=validate(b);step=tf*MIN;g=b.assign(bucket=((b.close_ms-1)//step+1)*step).groupby('bucket',sort=True)
    a=g.agg(open=('open','first'),high=('high','max'),low=('low','min'),close=('close','last'),volume=('volume','sum'),quote_volume=('quote_volume','sum'),n=('close_ms','size'),first=('close_ms','first'),last=('close_ms','last')).reset_index().rename(columns={'bucket':'close_ms'})
    a=a[(a.n==tf)&(a['first']==a.close_ms-step+MIN)&(a['last']==a.close_ms)][COLS].reset_index(drop=True)
    return a

def gaps(b,lo,hi):
    required=np.arange(lo+MIN,hi+MIN,MIN,dtype=np.int64); missing=np.setdiff1d(required,b.close_ms.to_numpy())
    if not len(missing):return []
    return [(int(a[0]-MIN),int(a[-1])) for a in np.split(missing,np.flatnonzero(np.diff(missing)!=MIN)+1)]

def wilder(a,p):
    # Same SMA seed and recurrence as rsi_market_core; independent copy.
    out=np.full(len(a),np.nan);d=np.diff(a)
    if len(d)<p:return out
    g=np.maximum(d[:p],0).mean();l=np.maximum(-d[:p],0).mean()
    for i in range(p,len(a)):
        if i>p:g=(g*(p-1)+max(d[i-1],0))/p;l=(l*(p-1)+max(-d[i-1],0))/p
        out[i]=50 if g==l==0 else 100 if l==0 else 100-100/(1+g/l)
    return out

class Memory:
    """V2-inspired strict +/-2 pivots, separated >=4 bars, immutable band anchored
    at first pivot. Range levels are rolling snapshots; clusters live 24h since
    last confirmed anchor, not refitted using future anchors. No imports from live."""
    def __init__(self,tf):self.tf=tf;self.levels={};self.ranges={};self.pending={1:[], -1:[]};self.clusters={1:[], -1:[]}
    def level(self,key,side,price,first,known,family,anchors):
        if key not in self.levels:self.levels[key]=dict(level_id=key,side=side,center=price,low=price*(1-TOL/2),high=price*(1+TOL/2),first_anchor_ms=first,level_first_known_ms=known,family=family,anchors_at_creation=anchors)
        return self.levels[key]
    def update(self,i,t,h,l):
        now=int(t[i]);step=self.tf*MIN
        for s,v in ((1,h),(-1,l)):
            for w in WINDOWS:
                if w%self.tf or w>TTL:continue
                n=w//self.tf
                if n<3 or i+1<n:continue
                z=v[i+1-n:i+1];j=i+1-n+int(np.argmax(z) if s==1 else np.argmin(z));p=float(v[j]);key=f'R:{s}:{int(t[j])}'
                self.ranges[s,w]=self.level(key,s,p,int(t[j]),now,'RANGE',1)
            self.pending[s]=[p for p in self.pending[s] if now-p[2]<=TTL*MIN]
            self.clusters[s]=[p for p in self.clusters[s] if now-p['last']<=TTL*MIN]
            if i<4:continue
            j=i-2;neighbors=v[i-4:i+1];p=float(v[j]);others=np.delete(neighbors,2)
            if not ((p>others).all() if s==1 else (p<others).all()):continue
            anchor=int(t[j]);matched=False
            for c in self.clusters[s]:
                if abs(p/c['price']-1)<=TOL/2 and anchor-c['anchor']>=4*step:
                    c['last']=now;c['anchor']=anchor;matched=True;break
            if matched:continue
            candidates=[q for q in self.pending[s] if abs(p/q[0]-1)<=TOL/2 and anchor-q[1]>=4*step]
            if candidates:
                q=min(candidates,key=lambda a:(abs(p/a[0]-1),a[1]));key=f'P:{s}:{q[1]}:{anchor}'
                lv=self.level(key,s,q[0],q[1],now,'PIVOT_CLUSTER',2)
                self.clusters[s].append(dict(level=lv,price=q[0],last=now,anchor=anchor));self.pending[s].remove(q)
            else:self.pending[s].append((p,anchor,now))
    def active(self):
        a={v['level_id']:v for v in self.ranges.values()}
        for cs in self.clusters.values():
            for c in cs:a[c['level']['level_id']]=c['level']
        return list(a.values())

def scan(b,tf,start,end):
    if len(b)<2 or (np.diff(b.close_ms)!=tf*MIN).any():raise ValueError('Detector requires one contiguous aligned TF segment')
    t=b.close_ms.to_numpy();o,h,l,c,q=[b[k].to_numpy() for k in ('open','high','low','close','quote_volume')]
    r={p:wilder(c,p) for p in (6,9,14,21)}; mem=Memory(tf);contacts=[];signals=[];episodes={};broken={};nbase=60//tf
    for i in range(len(b)):
        now=int(t[i]);active=mem.active()
        if i>=max(2*120//tf, nbase+1) and now>start and now<=end and now-int(t[0])+tf*MIN>=WARM*MIN:
            atr=float(np.mean(np.maximum(h[i-14:i]-l[i-14:i],np.maximum(abs(h[i-14:i]-c[i-15:i-1]),abs(l[i-14:i]-c[i-15:i-1]))))) if i>=15 else np.nan
            base=float(np.median(q[i-nbase:i]));vr=q[i]/base if base>0 else np.nan
            ratios={}
            for w in (15,30,60,120):
                n=w//tf;prev=np.ptp([np.max(h[i-2*n:i-n]),np.min(l[i-2*n:i-n])])
                ratios[w]=(np.max(h[i-n:i])-np.min(l[i-n:i]))/prev if prev>0 else np.nan
            pre=c[i-1]/c[i-1-120//tf]-1 if i>120//tf else np.nan
            # For each side choose nearest eligible band from approach, and at most one breakout/defense contact per side/bar.
            for s in (1,-1):
                avail=[x for x in active if x['side']==s and ((c[i-1]<=x['high'] if s==1 else c[i-1]>=x['low']) or (x['level_id'] in broken and 0<now-broken[x['level_id']]<=60*MIN)) and h[i]>=x['low'] and l[i]<=x['high']]
                if not avail:continue
                lv=min(avail,key=lambda x:(abs(x['center']-c[i-1]),0 if x['family']=='PIVOT_CLUSTER' else 1,x['level_first_known_ms'],x['level_id']))
                lid=lv['level_id'];prior=episodes.get(lid);ep=prior if prior and now-prior['last']<=2*tf*MIN else dict(id=f'{lid}@{now}',first=now,last=now,n=0,emitted=set())
                ep['last']=now;ep['n']+=1;episodes[lid]=ep
                breakout=(c[i-1]<=lv['high']<c[i]) if s==1 else (c[i-1]>=lv['low']>c[i]); defense=(c[i]<lv['low']) if s==1 else (c[i]>lv['high']);direction=s if breakout else -s
                sweep=defense and (h[i]>lv['high'] if s==1 else l[i]<lv['low'])
                # PRE pressure from 3 strictly monotonic lows/highs, excludes activation.
                press=bool((np.diff(l[i-3:i])>0).all() if s==1 else (np.diff(h[i-3:i])<0).all())
                advance=abs(c[i]-c[i-1]); effort=bool(vr>=1.5 and atr>0 and advance<=.35*atr)
                # Exhaustion proxy, not formal divergence: extreme prior RSI then recovery.
                ex=bool((r[6][i-1]>=85 and r[6][i]<r[6][i-1]) if s==1 else (r[6][i-1]<=15 and r[6][i]>r[6][i-1]))
                # Failed prior breakout of same known zone, within 60 minutes.
                reclaim=bool(defense and lid in broken and 0<now-broken[lid]<=60*MIN)
                rules=[]
                if breakout or defense:rules.append('ALL_CONTACT')
                if breakout:
                    rules.append('ALL_BREAK');broken[lid]=now
                    bm=bool(s*pre<=0 and vr>=1.5)
                    if bm:rules.append('B_MICRO')
                    for w,ratio in ratios.items():
                        if ratio<=1:rules.append(f'COMP_{w}')
                    if bm and ratios[120]<=1:rules.append('B_COMP_120')
                    if press:rules.append('PRESSURE')
                if defense:
                    rules.append('ALL_DEFENSE')
                    if sweep:rules.append('SWEEP')
                    if effort:rules.append('EFFORT_PROXY')
                    if ex:rules.append('EXHAUSTION_PROXY')
                    if reclaim:rules.append('RECLAIM')
                obstacles=[x for x in active if x['side']==direction and (x['low']>c[i] if direction==1 else x['high']<c[i])]
                room=min((abs((x['low'] if direction==1 else x['high'])-c[i]) for x in obstacles),default=np.nan)
                rec=dict(**lv,episode_id=ep['id'],contact_ms=now,episode_first_ms=ep['first'],contact_count=ep['n'],feature_available_ms=now,signal_ms=now,decision_ms=now,entry_ms=now+MIN,direction=direction,breakout=breakout,defense=defense,sweep=sweep,pressure=press,effort_proxy=effort,exhaustion_proxy=ex,reclaim=reclaim,close=c[i],volume_ratio=vr,atr=atr,pre_return_120m_pct=pre*100,room_pct=room/c[i]*100,room_atr=room/atr if atr>0 else np.nan,obstacles=len(obstacles),**{f'compression_{w}':x for w,x in ratios.items()},**{f'rsi_{p}':v[i] for p,v in r.items()})
                contacts.append(rec)
                for rule in rules:
                    k=(rule,direction)
                    if k not in ep['emitted']:
                        signals.append(dict(**rec,rule=rule,event_id=f'{tf}:{lid}:{now}:{direction}:{rule}'));ep['emitted'].add(k)
        mem.update(i,t,h,l) # activation never sees level created at this close
    return pd.DataFrame(mem.levels.values()),pd.DataFrame(contacts),pd.DataFrame(signals)


def inventory(root,symbol):
    root=Path(root);out=[]
    for p in sorted(root.rglob('*')):
        if not p.is_file() or symbol not in p.name or not p.name.endswith(('.npz','.csv','.csv.gz','.parquet','.zip')):continue
        rec=dict(path=str(p),bytes=p.stat().st_size,status='UNREVIEWED')
        if p.suffix=='.npz':
            try:b,meta=load_npz(p,symbol);rec.update(status='VERIFIED_RSI_NPZ',rows=len(b),first_close=utc(int(b.close_ms.min())),last_close=utc(int(b.close_ms.max())),gaps=len(gaps(b,int(b.close_ms.min())-MIN,int(b.close_ms.max()))),sha256=meta['sha256'])
            except Exception as exc:rec.update(status='REJECTED',reason=str(exc))
        out.append(rec)
    return out

def main():
    ap=argparse.ArgumentParser(description=__doc__);sp=ap.add_subparsers(dest='cmd',required=True)
    inv=sp.add_parser('inventory');inv.add_argument('--root',required=True);inv.add_argument('--symbol',default='BTCUSDT')
    run=sp.add_parser('run');run.add_argument('--npz',action='append',required=True);run.add_argument('--start',required=True);run.add_argument('--split',required=True);run.add_argument('--end',required=True);run.add_argument('--tf',type=int,choices=(1,3,5,15),default=5);run.add_argument('--out',required=True);run.add_argument('--full-grid',action='store_true')
    a=ap.parse_args()
    if a.cmd=='inventory':print(json.dumps(inventory(a.root,a.symbol),indent=2));return
    from engine.live.data.quant_features_lux_micro_v1_matrix import run_pilot
    run_pilot(a)
if __name__=='__main__':main()
