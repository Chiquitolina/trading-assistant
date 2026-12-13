"""Offline V3.3 execution research. Immutable V3.1/V3.2 parent; no order API."""
import argparse
import json
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v1 as v1
from engine.live.data import quant_features_lux_horizontal_v2 as v2
from engine.live.data import quant_features_lux_horizontal_v3 as v3
from engine.live.data import quant_features_lux_horizontal_v31 as v31
from engine.live.data import quant_features_lux_horizontal_v32 as v32

VERSION = 'UQ_LUX_HORIZONTAL_V33'
# Keep manifest kind/version compatible with existing SCREEN and dashboard.
RECON_POLICY = 'V332_OPEN_ONLY_AUDITED'
OPEN_REVIEW_BPS = 5.0  # Diagnostic only; never a signal filter.
V332_RUNNER_SHA256 = 'f377fefccc8b2f3c4188ace448975bd67a0c67eec075419a7b5d53d2a1a33220'
V331_POLICY = 'V331_OPEN_ONLY_MAX_5BPS'
V331_RUNNER_SHA256 = '9e78894f34063f602a59bc564a9a81288f46702ba7308e9f3b11fa16dadf6b6a'
LEGACY_RUNNER_SHA256 = 'c23b5c80e995cd553d4ccda5e8c040865da203d44fe2c207d7c00a1382f8a98b'
MIN = 60000
HORIZONS = (1,3,5,10,15,20,30,45,60,90,120,240,480,720,1440,2880)
GRID = np.arange(1,21,dtype=float)/4
NEW = ('NEW_A','NEW_B','NEW_C')
OLD = ('ALL','VOL4','AGE24','BASE3','AGE24_BASE3','VOL4_CONTRACTION','VOL4_RECLAIM','VOL4_CONTINUATION','VOL4_OTHER')
RULES = OLD + NEW
LABELS = dict(zip(RULES,('Todas','Volumen >=4x','Volumen + edad >=24h','Volumen + rango 6h <=3%', 'Volumen + edad + base','Volumen + contraccion','Volumen + recuperacion','Volumen + continuacion','Volumen + OTHER','NUEVA A | OTHER + 6 < volumen <= 20','NUEVA B | A + 2 < retorno ruptura <= 4%', 'NUEVA C | A + base maxima 3, 4 o 6h')))


def cohorts(e):
    q = v31.cohorts(e)
    a = q['VOL4_OTHER'][q['VOL4_OTHER'].volume_ratio.gt(6)&q['VOL4_OTHER'].volume_ratio.le(20)]
    q.update(NEW_A=a,NEW_B=a[a.signal_return_pct.gt(2)&a.signal_return_pct.le(4)],NEW_C=a[a.base_hours_3pct.isin([3,4,6])])
    return q


def checked(root,m,name):
    p=Path(root)/name
    if v32.hashfile(p)!=m['hashes'][name]:raise ValueError('Hash mismatch '+str(p))
    return pd.read_csv(p)


def parent(root):
    root=Path(root);m=json.loads((root/'summary.json').read_text())
    if m.get('version')!=v31.VERSION or m.get('phase')!='COMPLETE':raise ValueError('Require COMPLETE V3.1/V3.2 parent')
    e=checked(root,m,'events.csv.gz')
    if e.event_id.duplicated().any() or e.duplicated(['symbol','signal_ms']).any():raise ValueError('Duplicate parent events')
    if not (e.signal_ms-e.asof_ms).eq(v1.STEP).all() or not (e.focus_first_seen_ms<=e.asof_ms).all() or not (e.focus_last_seen_ms<=e.asof_ms).all():raise ValueError('Invalid PRE time')
    return m,e


def context(root,m):
    """Closed 30m cross-section; same fixed covered universe, never forward fill."""
    parts=[];btc=None
    for s in m['symbols']:
        b=v1.validate(checked(root,m,f'{s}_bars.csv.gz')).set_index('close_ms')
        idx=b.index.to_series();r6=b.close/b.close.shift(12)-1;r24=b.close/b.close.shift(48)-1
        r6=r6.where(idx-idx.shift(12)==12*v1.STEP);r24=r24.where(idx-idx.shift(48)==48*v1.STEP)
        vol=b.quote_volume/b.quote_volume.shift().rolling(20,min_periods=20).median();vol=vol.where((idx-idx.shift(20)==20*v1.STEP)&np.isfinite(vol))
        x=pd.DataFrame({'close_ms':b.index,'up6':(r6>0).where(r6.notna()).values,'up24':(r24>0).where(r24.notna()).values,'highvol':(vol>=4).where(vol.notna()).values})
        parts.append(x)
        if s=='BTCUSDT':btc=pd.DataFrame({'close_ms':b.index,'btc_ret_6h_pct':r6.values*100,'btc_ret_24h_pct':r24.values*100,'btc_volume_ratio':vol.values})
    p=pd.concat(parts,ignore_index=True);g=p.groupby('close_ms');out=g.agg(breadth_n_6h=('up6','count'),breadth_up_6h_pct=('up6','mean'),breadth_n_24h=('up24','count'),breadth_up_24h_pct=('up24','mean'),breadth_n_vol=('highvol','count'),breadth_vol4_pct=('highvol','mean')).reset_index()
    for c in ('breadth_up_6h_pct','breadth_up_24h_pct','breadth_vol4_pct'):out[c]=pd.to_numeric(out[c])*100
    if btc is not None:out=out.merge(btc,on='close_ms',how='left',validate='one_to_one')
    else:
        for c in ('btc_ret_6h_pct','btc_ret_24h_pct','btc_volume_ratio'):out[c]=np.nan
    return out


def screen(root,out):
    m,e=parent(root);o=checked(root,m,'outcomes.csv.gz');out=Path(out);out.mkdir(parents=True,exist_ok=False)
    if o.duplicated(['event_id','horizon_min']).any() or set(o.event_id)!=set(e.event_id):raise ValueError('POST identities')
    rows=[]
    for pop,f in [('ALL',e),('UNSEEN_SYMBOLS',e[~e.symbol.isin(v32.PILOT)])]:
        for rule,q in cohorts(f).items():
            for cd in (-1,0,60,120,240):
                a=v31.select(q,cd);z=o[o.event_id.isin(a.event_id)]
                for h in v3.HORIZONS:
                    y=z[(z.horizon_min==h)&(z.status=='OK')].net_pct;n=len(y)
                    rows.append(dict(population=pop,rule=rule,cooldown_min=cd,horizon_min=h,selected=len(a),evaluable=n,mean_pct=y.mean(),median_pct=y.median(),positive_pct=100*(y>0).mean() if n else np.nan,mean_without_best_pct=y.drop(y.idxmax()).mean() if n>1 else np.nan))
    pd.DataFrame(rows).to_csv(out/'screen.csv',index=False)
    ctx=context(root,m);counts=e.groupby('signal_ms').symbol.nunique();ctx['activation_symbols']=ctx.close_ms.map(counts).fillna(0).astype(int);ctx.to_csv(out/'context.csv.gz',index=False)
    v32.write_json(out/'summary.json',dict(version=VERSION,kind='SCREEN',phase='COMPLETE',parent=str(Path(root).resolve()),parent_sha256=v32.hashfile(Path(root)/'summary.json'),events=len(e),hashes={n:v32.hashfile(out/n) for n in ('screen.csv','context.csv.gz')}))
    print('V33 SCREEN COMPLETE',len(e),flush=True)


def validate_minute(b):
    b=b[v1.COLS].copy().sort_values('close_ms').reset_index(drop=True)
    for c in v1.COLS:b[c]=pd.to_numeric(b[c],errors='raise')
    if not np.isfinite(b.to_numpy()).all() or b.close_ms.duplicated().any() or (b.close_ms%MIN!=0).any():raise ValueError('Invalid 1m timestamp or value')
    if (b[['open','high','low','close']]<=0).any().any() or (b[['volume','quote_volume']]<0).any().any() or (b.high<b[['open','close','low']].max(axis=1)).any() or (b.low>b[['open','close','high']].min(axis=1)).any():raise ValueError('Invalid 1m OHLCV')
    b.close_ms=b.close_ms.astype('int64');return b


def download_minute(s,lo,hi):
    rows=[];cursor=lo
    while cursor<hi:
        req=Request('https://fapi.binance.com/fapi/v1/klines?'+urlencode(dict(symbol=s,interval='1m',startTime=cursor,endTime=hi-1,limit=1000)),headers={'User-Agent':'UQ-Research/1.0'})
        for attempt in range(3):
            try:
                with urlopen(req,timeout=30) as r:data=json.load(r)
                break
            except HTTPError as ex:
                if ex.code in (418,429,451):raise v32.PauseDownload(f'HTTP {ex.code}; pause, do not retry') from ex
                if ex.code<500 or attempt==2:raise
                time.sleep(3*(attempt+1))
            except (OSError,TimeoutError):
                if attempt==2:raise
                time.sleep(3*(attempt+1))
        if not isinstance(data,list):raise ValueError('Invalid Binance response')
        if not data:break
        for k in data:
            t=int(k[0]);c=int(k[6])+1
            if c!=t+MIN:raise ValueError('Invalid Binance candle duration')
            if lo<=t and c<=hi:rows.append([c,*map(float,k[1:6]),float(k[7])])
        nxt=int(data[-1][0])+MIN
        if nxt<=cursor:raise ValueError('Pagination did not advance')
        cursor=nxt;time.sleep(.2)
    return validate_minute(pd.DataFrame(rows,columns=v1.COLS))


def load_minute(s,lo,hi,local):
    if not local:return download_minute(s,lo,hi)
    for n in (f'{s}_1m.csv.gz',f'{s}_1m.csv',f'{s}.csv.gz',f'{s}.csv'):
        p=Path(local)/n
        if p.is_file():
            b=validate_minute(pd.read_csv(p));return b[b.close_ms.gt(lo)&b.close_ms.le(hi)].reset_index(drop=True)
    raise FileNotFoundError('Missing canonical 1m '+s)


def reconcile_30m(b,ref,lo=None,hi=None):
    """Keep exact old OHLC/quote-volume tolerances; separately classify OPEN only.
    Accept OPEN-only discrepancies within the common observed H/L range.
    Five bps is a diagnostic review threshold, not an acceptance cap.
    No prices are altered. Missing groups and any other mismatch remain blocking.
    The parent's 48h POST is shorter than prepare's 49h; compare actual overlap.
    """
    r=ref.set_index('close_ms').sort_index()
    if lo is None:lo=int(b.close_ms.min())-MIN if len(b) else int(r.index.min())-v1.STEP
    if hi is None:hi=int(b.close_ms.max()) if len(b) else int(r.index.max())
    # Expected fully enclosed parent groups, including missing boundary minutes.
    expected=r[(r.index-v1.STEP>=lo)&(r.index<=hi)]
    x=b.sort_values('close_ms').copy();x['t']=((x.close_ms-1)//v1.STEP+1)*v1.STEP
    z=x.groupby('t').agg(n=('close_ms','size'),open=('open','first'),high=('high','max'),low=('low','min'),close=('close','last'),quote_volume=('quote_volume','sum'))
    cols=['open','high','low','close','quote_volume']
    y=z[z.n==30].join(expected[cols],how='inner',rsuffix='_ref')
    checks=pd.DataFrame(index=y.index)
    for c in cols:
        rt,at=(1e-5,1e-5) if c=='quote_volume' else (1e-8,1e-12)
        checks[c]=np.isclose(y[c],y[c+'_ref'],rtol=rt,atol=at)
    exact=checks.all(axis=1);details=[];accepted=0;blocking=0;review=0;max_bps=0.0
    for t in y.index[~exact]:
        row=y.loc[t];bad=[c for c in cols if not bool(checks.loc[t,c])]
        diff_bps=float(10000*(row.open/row.open_ref-1))
        common_low=max(row.low,row.low_ref);common_high=min(row.high,row.high_ref)
        within=all((v>=common_low or np.isclose(v,common_low,rtol=1e-8,atol=1e-12)) and (v<=common_high or np.isclose(v,common_high,rtol=1e-8,atol=1e-12)) for v in (row.open,row.open_ref))
        allow=bad==['open'] and within
        needs_review=bool(allow and abs(diff_bps)>OPEN_REVIEW_BPS+1e-9)
        if allow:
            accepted+=1;review+=int(needs_review);max_bps=max(max_bps,abs(diff_bps))
        else:blocking+=1
        details.append(dict(close_ms=int(t),status='OPEN_MISMATCH_ACCEPTED' if allow else 'BLOCKING_MISMATCH',fields=bad,open_diff_bps=diff_bps,review_over_5bps=needs_review,values={c:dict(minute=float(row[c]),parent=float(row[c+'_ref'])) for c in bad}))
    missing=sorted(set(map(int,expected.index))-set(map(int,y.index)))
    return dict(policy=RECON_POLICY,groups=len(y),matched=int(exact.sum()),mismatch=int((~exact).sum()),accepted_open_only=accepted,open_only_over_5bps=review,max_abs_accepted_open_bps=max_bps,blocking_mismatch=blocking,missing_groups=len(missing),missing_group_close_ms=missing,expected_groups=len(expected),details=details)


def audit_minute_shard(b,ref,lo,hi):
    full=bool(len(b)==(hi-lo)//MIN and len(b)>0 and int(b.close_ms.iloc[0])==lo+MIN and int(b.close_ms.iloc[-1])==hi and b.close_ms.diff().iloc[1:].eq(MIN).all())
    rec=reconcile_30m(b,ref,lo,hi)
    return full,rec


def require_reconciliation(s,full,rec):
    if not full or rec['blocking_mismatch'] or rec['missing_groups'] or not rec['groups']:
        raise ValueError(f'1m coverage/reconciliation blocked {s}: full={full}, {rec}')


def upgrade_plan(pp,plan,requested):
    """Explicitly migrate only identical unfinished V33/V331/V332 plans with known hashes."""
    old=json.loads(pp.read_text())
    if old==plan:return
    original={k:v for k,v in plan.items() if k!='reconciliation_policy'}
    original['runner_sha256']=LEGACY_RUNNER_SHA256
    previous=dict(plan,runner_sha256=V331_RUNNER_SHA256,reconciliation_policy=V331_POLICY)
    previous332=dict(plan,runner_sha256=V332_RUNNER_SHA256)
    if not requested or old not in (original,previous,previous332):
        raise ValueError('Different plan; use another directory (or --upgrade-checkpoint for exact V33/V331/V332 plan)')
    backup=pp.with_name('plan_v33_original.json' if old==original else 'plan_v331_original.json' if old==previous else 'plan_v332_original.json')
    if backup.exists():
        if json.loads(backup.read_text())!=old:raise ValueError('Legacy plan backup mismatch')
    else:v32.write_json(backup,old)
    v32.write_json(pp,plan)


def early_events(s,b30,b1,start,end):
    """Independent universe, no use of final 30m close/volume or final V3 membership.
    First 1m up-cross before final close, highest band crossed in that minute.
    V2 detections available at prior 30m close only. One candidate per 30m.
    """
    d,_=v2.scan(b30);groups={int(t):g for t,g in d.groupby('asof_ms',sort=False)};mem={};res=[]
    ts=b1.close_ms.to_numpy();cl=b1.close.to_numpy();prev_t=None
    for r in b30.itertuples(index=False):
        t=int(r.close_ms)
        if prev_t is not None and t-prev_t!=v1.STEP:mem={}
        prev_t=t;mem={k:a for k,a in mem.items() if t-a['last']<=v2.TTL}
        for a in groups.get(t,pd.DataFrame()).itertuples(index=False):
            if a.memory_id in mem:mem[a.memory_id]['last']=t
            else:mem[a.memory_id]=dict(last=t,first=int(a.first_seen_ms),high=float(a.high),low=float(a.low),center=float(a.center),mid=a.memory_id)
        if t+v1.STEP<=start or t>=end or not mem:continue
        # Actual contiguous 29 closes before 30m confirmation; first previous close is known 30m close.
        i=np.searchsorted(ts,t+MIN);j=min(i+29,len(ts))
        levels=sorted(mem.values(),key=lambda a:(a['high'],a['mid']));hi=np.array([a['high'] for a in levels]);prev=float(r.close)
        for k in range(i,j):
            if ts[k]!=t+(k-i+1)*MIN:break
            now=float(cl[k]);ix=np.searchsorted(hi,now,side='left')-1
            if ix>=0 and prev<=hi[ix]<now:
                a=levels[ix];sig=int(ts[k]);
                if start<=sig<end:res.append(dict(event_id=f'EARLY:{s}:{sig}',symbol=s,signal_ms=sig,asof_ms=t,focus_id=a['mid'],focus_high=a['high'],focus_low=a['low'],focus_center=a['center'],focus_first_seen_ms=a['first'],volume_ratio=np.nan,episode_id=f'EARLY:{s}:{t}'))
                break
            prev=now
    return pd.DataFrame(res,columns=['event_id','symbol','signal_ms','asof_ms','focus_id','focus_high','focus_low','focus_center','focus_first_seen_ms','volume_ratio','episode_id'])


def prepare(a):
    root=Path(a.run);m,e=parent(root);out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    if a.max_new<0:raise ValueError('max-new >=0')
    if a.early and 'ALL' not in a.rules:raise ValueError('Independent early requires --rules ALL; no outcome-dependent symbol selection')
    selected=set().union(*(set(cohorts(e)[r].symbol) for r in a.rules));syms=sorted(m['symbols'] if a.early else selected)
    if a.symbols:
        requested=v32.universe('',a.symbols)
        if not set(requested)<=set(m['symbols']):raise ValueError('Unknown parent symbol')
        syms=sorted(set(syms)&set(requested))
    if not syms:raise ValueError('No candidate symbols')
    if 'plan' in m:start,end=int(m['plan']['start_ms']),int(m['plan']['end_ms'])
    else:start,end=int(e.signal_ms.min()),int(e.signal_ms.max())+v1.STEP
    # Entire test window plus 1 day pre for chart / checks and 48h+1h post for retest.
    lo=start-v32.DAY;hi=end+(2880+60)*MIN
    if hi>int(time.time()*1000)//MIN*MIN:raise ValueError('Full POST through 49h not yet available')
    plan=dict(version=VERSION,parent=str(root.resolve()),parent_sha256=v32.hashfile(root/'summary.json'),runner_sha256=v32.hashfile(__file__),reconciliation_policy=RECON_POLICY,rules=sorted(set(a.rules)),symbols=syms,start_ms=start,end_ms=end,lo_ms=lo,hi_ms=hi,early=a.early,input_dir=str(Path(a.input_dir).resolve()) if a.input_dir else None)
    pp=out/'plan.json'
    if (out/'summary.json').exists():raise ValueError('Finalized run immutable')
    if pp.exists():upgrade_plan(pp,plan,getattr(a,'upgrade_checkpoint',False))
    else:v32.write_json(pp,plan)
    folder=out/'minutes';folder.mkdir(exist_ok=True);records=[];blocked=[];new=0
    quarantine=out/'quarantine';quarantine.mkdir(exist_ok=True)
    for s in syms:
        marker=folder/f'{s}.json';path=folder/f'{s}_1m.csv.gz';early=folder/f'{s}_early.csv.gz'
        if marker.exists():
            r=json.loads(marker.read_text());
            for n,h in r['hashes'].items():
                if v32.hashfile(folder/n)!=h:raise ValueError('Minute shard hash mismatch '+n)
            if r.get('symbol')!=s or path.name not in r['hashes']:raise ValueError('Invalid checkpoint identity '+s)
            # Revalidate every reused minute shard against the immutable 30m parent.
            b=validate_minute(pd.read_csv(path,float_precision="round_trip"));ref=v1.validate(checked(root,m,f'{s}_bars.csv.gz'))
            full,rec=audit_minute_shard(b,ref,lo,hi)
            require_reconciliation(s,full,rec)
            if r.get('reconciliation',{}).get('policy')!=RECON_POLICY:
                if r.get('reconciliation',{}).get('policy')==V331_POLICY:
                    r['v331_reconciliation']=r['reconciliation']
                else:r['legacy_reconciliation']=r['reconciliation']
                r.update(reconciliation=rec,full=full,bars=len(b),expected=(hi-lo)//MIN)
                v32.write_json(marker,r)
                print('V332 REVALIDATED CHECKPOINT',s,len(b),flush=True)
            elif r['reconciliation']!=rec or r.get('full')!=full or r.get('bars')!=len(b):raise ValueError('Checkpoint audit mismatch '+s)
            records.append(r);continue
        qm=quarantine/f'{s}.json';qp=quarantine/f'{s}_1m.csv.gz'
        if qm.exists():
            qr=json.loads(qm.read_text())
            if qr.get('symbol')!=s or qr.get('status')!='QUARANTINED' or v32.hashfile(qp)!=qr.get('sha256'):
                raise ValueError('Quarantine identity/hash mismatch '+s)
            b=validate_minute(pd.read_csv(qp,float_precision='round_trip'))
            ref=v1.validate(checked(root,m,f'{s}_bars.csv.gz'));full,rec=audit_minute_shard(b,ref,lo,hi)
            if qr.get('reconciliation')!=rec or qr.get('full')!=full or qr.get('bars')!=len(b):raise ValueError('Quarantine audit mismatch '+s)
            blocked.append(qr);print('V333 QUARANTINE REUSED',s,flush=True);continue
        if a.max_new and new>=a.max_new:continue
        new+=1
        try:b=load_minute(s,lo,hi,a.input_dir)
        except v32.PauseDownload as exc:print('DOWNLOAD PAUSED',s,exc,flush=True);break
        ref=v1.validate(checked(root,m,f'{s}_bars.csv.gz'));full,rec=audit_minute_shard(b,ref,lo,hi)
        # Keep the diagnostics even when a symbol is blocked; no validated marker.
        audit=out/'reconciliation';audit.mkdir(exist_ok=True)
        v32.write_json(audit/f'{s}.json',dict(symbol=s,full=full,bars=len(b),reconciliation=rec))
        if not full or rec['blocking_mismatch'] or rec['missing_groups'] or not rec['groups']:
            # Preserve raw observations separately; never issue a validated marker.
            b.to_csv(qp,index=False)
            qr=dict(symbol=s,status='QUARANTINED',full=full,bars=len(b),expected=(hi-lo)//MIN,reconciliation=rec,sha256=v32.hashfile(qp))
            v32.write_json(qm,qr);blocked.append(qr)
            print('V333 QUARANTINED',s,'blocking',rec['blocking_mismatch'],'missing',rec['missing_groups'],'full',full,flush=True)
            continue
        require_reconciliation(s,full,rec)
        b.to_csv(path,index=False);hashes={path.name:v32.hashfile(path)}
        if a.early:
            early_events(s,ref,b,start,end).to_csv(early,index=False);hashes[early.name]=v32.hashfile(early)
        r=dict(symbol=s,bars=len(b),expected=(hi-lo)//MIN,full=full,reconciliation=rec,hashes=hashes);v32.write_json(marker,r);records.append(r);print('V33 MINUTES',s,len(b),{k:rec[k] for k in ('groups','matched','accepted_open_only','open_only_over_5bps','max_abs_accepted_open_bps','blocking_mismatch','missing_groups')},flush=True)
    audit_totals=dict(accepted_open_only=sum(r['reconciliation']['accepted_open_only'] for r in records),open_only_over_5bps=sum(r['reconciliation']['open_only_over_5bps'] for r in records),max_abs_accepted_open_bps=max((r['reconciliation']['max_abs_accepted_open_bps'] for r in records),default=0.0))
    pending=sorted(set(syms)-{r['symbol'] for r in records}- {r['symbol'] for r in blocked})
    v32.write_json(out/'coverage.json',{'requested':len(syms),'records':records,'quarantined':blocked,'pending':pending,'open_audit_totals':audit_totals,'phase':'COMPLETE' if len(records)==len(syms) else 'BLOCKED' if not pending else 'CHECKPOINT'})
    if len(records)!=len(syms):
        print('V333 COVERAGE',len(records),'validated',len(blocked),'quarantined',len(pending),'pending','/',len(syms),flush=True)
        if not pending:print('V333 AUDIT COMPLETE; MINUTES NOT COMPLETE; NO PORTFOLIO',flush=True)
        return
    v32.write_json(out/'summary.json',dict(version=VERSION,kind='MINUTES',phase='COMPLETE',plan=plan,records=records,open_audit_totals=audit_totals));print('V33 MINUTES COMPLETE',len(records),flush=True)


def entries(q,b,mode):
    """Return entry timestamp, or explicit NO_RETEST / MISSING_MINUTES. Retest is
    first touch of band followed by close above upper within 60m, invalidated
    by close below lower. All decisions on closed minutes, entry next open."""
    t=b.close_ms.to_numpy();lo=b.low.to_numpy();hi=b.high.to_numpy();c=b.close.to_numpy();rows=[]
    for x in q.itertuples(index=False):
        sig=int(x.signal_ms);entry=sig;status='OK'
        if mode=='RETEST':
            i=np.searchsorted(t,sig+MIN);j=i+60;entry=None;touched=False;status='NO_RETEST'
            for k in range(i,min(j,len(t))):
                if t[k]!=sig+(k-i+1)*MIN:status='MISSING_MINUTES';break
                if c[k]<x.focus_low:status='INVALIDATED';break
                if lo[k]<=x.focus_high and hi[k]>=x.focus_low:touched=True
                if touched and c[k]>x.focus_high:entry=int(t[k]);status='OK';break
            else:
                if len(t)<j:status='MISSING_MINUTES'
        if entry is not None:
            i=np.searchsorted(t,entry+MIN)
            if i==len(t) or t[i]!=entry+MIN:status='MISSING_MINUTES';entry=None
        rows.append(dict(event_id=x.event_id,symbol=x.symbol,signal_ms=sig,entry_ms=entry,status=status,priority=float(x.volume_ratio) if np.isfinite(x.volume_ratio) else 0.))
    return pd.DataFrame(rows,columns=['event_id','symbol','signal_ms','entry_ms','status','priority'])


def path_record(b,entry,max_h=max(HORIZONS)):
    t=b.close_ms.to_numpy();i=np.searchsorted(t,entry+MIN);n=min(max_h,len(t)-i)
    if n<=0:return None
    z=t[i:i+n];bad=np.flatnonzero(z!=entry+MIN*np.arange(1,n+1));n=int(bad[0]) if len(bad) else n
    if not n:return None
    w=b.iloc[i:i+n];price=float(w.open.iloc[0]);op=w.open.to_numpy()/price;hi=w.high.to_numpy()/price;lo=w.low.to_numpy()/price;cl=w.close.to_numpy()/price
    tp=1+GRID/100;sl=1-GRID/100
    # first minute high/low hit for every threshold, monotone prefix search.
    ti=np.searchsorted(np.maximum.accumulate(hi),tp);si=np.searchsorted(np.maximum.accumulate(-lo),-sl)
    return dict(entry=price,n=n,op=op,cl=cl,ti=ti,si=si,hi=hi,lo=lo)


def trade_grid(p,h,fee=v3.FEE_BPS,slip=v3.SLIP_BPS):
    """20x20 ordered TP/SL (gross levels), minute-close exit occupancy.
    Opening gap first; adverse stop at open, favorable TP at threshold;
    otherwise same-minute dual hit => stop first. No tick-level claim."""
    if p is None or p['n']<h:return None
    tp=1+GRID[:,None]/100;sl=1-GRID[None,:]/100
    ti=np.broadcast_to(p['ti'][:,None],(20,20));si=np.broadcast_to(p['si'][None,:],(20,20));k=np.minimum(ti,si);hit=k<h;safe=np.minimum(k,h-1);op=p['op'][safe]
    both=hit&(ti==si);take=hit&((ti<si)|(both&(op>=tp)))
    stop=hit&~take
    # If stop hit first but bar opens above TP, high would have hit TP at same time; handled above.
    raw=np.where(take,tp,np.where(stop,np.minimum(op,sl),p['cl'][h-1]));duration=np.where(hit,k+1,h)
    mult=(1-slip/10000)*(1-fee/10000)/((1+slip/10000)*(1+fee/10000))
    net=(raw*mult-1)*100
    ambiguity=both&(op<tp)&(op>sl)
    reason=np.where(take,'TP',np.where(stop,'SL','TIME'))
    return net,duration,ambiguity,reason,raw*p['entry']


def portfolio(trades,slots,capital=10000.):
    """Unlevered cash ledger. Equal slot budget based on cash + open cost basis.
    Exit before entry at same timestamp; simultaneous priority then symbol.
    No future-return ranking. Realized/accounting drawdown, not marked-to-market."""
    cash=float(capital);active=[];peak=float(capital);dd=0.;taken=[];skipped=[];ledger=[]
    def settle(t):
        nonlocal cash,peak,dd,active
        for p in sorted([p for p in active if p['exit_ms']<=t],key=lambda p:(p['exit_ms'],p['symbol'],p['event_id'])):
            cash+=p['notional']*(1+p['net_pct']/100);active.remove(p)
            eq=cash+sum(x['notional'] for x in active);peak=max(peak,eq);dd=min(dd,100*(eq/peak-1));ledger.append(dict(time_ms=p['exit_ms'],equity_book=eq,event_id=p['event_id'],symbol=p['symbol']))
    for r in trades.sort_values(['entry_ms','priority','symbol','event_id'],ascending=[True,False,True,True]).to_dict('records'):
        settle(r['entry_ms']);eq=cash+sum(x['notional'] for x in active);n=min(cash,eq/slots)
        if len(active)>=slots or any(p['symbol']==r['symbol'] for p in active) or n<=0:skipped.append(r['event_id']);continue
        p=dict(r,notional=n);cash-=n;active.append(p);taken.append(p)
    settle(float('inf'))
    return dict(slots=slots,executed=len(taken),omitted=len(skipped),end_equity=cash,return_pct=100*(cash/capital-1),book_drawdown_pct=dd),pd.DataFrame(taken),pd.DataFrame(ledger)


def evaluate(a):
    prep=Path(a.prepared);pm=json.loads((prep/'summary.json').read_text());pl=pm['plan'];root=Path(pl['parent']);m,e=parent(root)
    if pm.get('version')!=VERSION or pm.get('kind')!='MINUTES' or pm.get('phase')!='COMPLETE' or v32.hashfile(root/'summary.json')!=pl['parent_sha256']:raise ValueError('Prepared/parent mismatch')
    if a.rule=='EARLY_INDEPENDENT':
        if not pl['early'] or a.mode!='EARLY':raise ValueError('Independent early requires early preparation and mode EARLY')
        parts=[]
        for r in pm['records']:
            n=r['symbol']+'_early.csv.gz';p=prep/'minutes'/n
            if v32.hashfile(p)!=r['hashes'][n]:raise ValueError('Early hash mismatch')
            parts.append(pd.read_csv(p))
        q=pd.concat(parts,ignore_index=True)
    else:
        if a.mode=='EARLY' or a.rule not in pl['rules'] and 'ALL' not in pl['rules']:raise ValueError('Rule not prepared; use new prepare with rule or ALL')
        q=cohorts(e)[a.rule]
    if a.population=='UNSEEN_SYMBOLS':q=q[~q.symbol.isin(v32.PILOT)]
    q=q[q.symbol.isin(pl['symbols'])];q=v31.select(q,a.cooldown)
    if q.empty:raise ValueError('No selected opportunities')
    # Refuse to simulate a capital-constrained portfolio on an incomplete data set.
    # Otherwise later missing bars can silently remove a signal and free capital.
    bad=[r['symbol'] for r in pm['records'] if not r['full']]
    if bad:raise ValueError('Incomplete minute coverage; no portfolio: '+','.join(bad))
    hs=sorted(set(a.horizons));
    if a.portfolio_horizon not in hs:raise ValueError('Portfolio horizon must be included in horizons')
    if a.all_portfolio_horizons and not a.portfolio_grid:raise ValueError('Use --portfolio-grid with --all-portfolio-horizons')
    ti=int(round(a.tp*4))-1;si=int(round(a.sl*4))-1
    if not (0<=ti<20 and 0<=si<20 and GRID[ti]==a.tp and GRID[si]==a.sl):raise ValueError('TP/SL grid 0.25 to 5')
    out=Path(a.out);out.mkdir(parents=True,exist_ok=False);sums={h:np.zeros((20,20)) for h in hs};pos={h:np.zeros((20,20),dtype=int) for h in hs};amb={h:np.zeros((20,20),dtype=int) for h in hs};counts={h:0 for h in hs};entry_rows=[];trade_rows=[];rmap={r['symbol']:r for r in pm['records']};fee=float(m['fee_bps']);slip=float(m['slip_bps']);gridtrades={h:[] for h in (hs if a.all_portfolio_horizons else [a.portfolio_horizon])}
    for s,g in q.groupby('symbol',sort=True):
        mismatch_bps={int(d['close_ms'])-v1.STEP:abs(float(d['open_diff_bps'])) for d in rmap[s].get('reconciliation',{}).get('details',[]) if d['status']=='OPEN_MISMATCH_ACCEPTED'}
        mismatch_opens=sorted(mismatch_bps)
        n=s+'_1m.csv.gz';path=prep/'minutes'/n
        if v32.hashfile(path)!=rmap[s]['hashes'][n]:raise ValueError('Minute hash mismatch '+s)
        b=validate_minute(pd.read_csv(path,float_precision="round_trip"));en=entries(g,b,a.mode);entry_rows.append(en)
        for r in en[en.status=='OK'].itertuples(index=False):
            p=path_record(b,int(r.entry_ms),max(hs))
            for h in hs:
                v=trade_grid(p,h,fee,slip)
                if v is None:continue
                net,dur,ab,reason,raw=v;sums[h]+=net;pos[h]+=net>0;amb[h]+=ab;counts[h]+=1
                base=dict(event_id=r.event_id,symbol=s,signal_ms=r.signal_ms,entry_ms=int(r.entry_ms),priority=r.priority)
                if a.portfolio_grid and h in gridtrades:gridtrades[h].append((base,net.copy(),dur.copy()))
                if h==a.portfolio_horizon:
                    trade_rows.append(dict(base,exit_ms=int(r.entry_ms+dur[ti,si]*MIN),entry_price=p['entry'],exit_price=float(raw[ti,si]),net_pct=float(net[ti,si]),reason=str(reason[ti,si]),ambiguous=bool(ab[ti,si]),open_mismatch_at_entry=int(r.entry_ms) in mismatch_opens,open_mismatch_in_path=any(int(r.entry_ms)<=t<int(r.entry_ms+dur[ti,si]*MIN) for t in mismatch_opens),open_mismatch_entry_abs_bps=mismatch_bps.get(int(r.entry_ms),0.0),open_mismatch_path_max_abs_bps=max((mismatch_bps[t] for t in mismatch_opens if int(r.entry_ms)<=t<int(r.entry_ms+dur[ti,si]*MIN)),default=0.0)))
        print('V33 EVAL',s,len(g),flush=True)
    rows=[]
    for h in hs:
        for i,tp in enumerate(GRID):
            for j,sl in enumerate(GRID):
                n=counts[h];rows.append(dict(horizon_min=h,tp_pct=tp,sl_pct=sl,selected=len(q),evaluable=n,censored_or_no_entry=len(q)-n,mean_net_pct=sums[h][i,j]/n if n else np.nan,positive_pct=100*pos[h][i,j]/n if n else np.nan,ambiguous_minutes=int(amb[h][i,j])))
    pd.DataFrame(rows).to_csv(out/'matrix.csv',index=False);en=pd.concat(entry_rows,ignore_index=True);en['decision_ms']=en.entry_ms
    if a.context_screen:
        sc=Path(a.context_screen);sm=json.loads((sc/'summary.json').read_text())
        if sm.get('kind')!='SCREEN' or sm.get('phase')!='COMPLETE' or sm.get('parent_sha256')!=pl['parent_sha256']:raise ValueError('Context parent mismatch')
        ctx=checked(sc,sm,'context.csv.gz').rename(columns={'close_ms':'context_asof_ms'})
        en['context_asof_ms']=(en.decision_ms//v1.STEP)*v1.STEP
        en=en.merge(ctx,on='context_asof_ms',how='left',validate='many_to_one')
    en.to_csv(out/'entries.csv.gz',index=False)
    if (en.status=='MISSING_MINUTES').any() or counts[a.portfolio_horizon]!=int((en.status=='OK').sum()):raise ValueError('Incomplete trade path; no portfolio')
    cols=['event_id','symbol','signal_ms','entry_ms','priority','exit_ms','entry_price','exit_price','net_pct','reason','ambiguous','open_mismatch_at_entry','open_mismatch_in_path','open_mismatch_entry_abs_bps','open_mismatch_path_max_abs_bps'];tr=pd.DataFrame(trade_rows,columns=cols);tr.to_csv(out/'trades.csv.gz',index=False)
    pf=[];taken=[];led=[]
    for slots in range(1,11):
        z,x,y=portfolio(tr,slots,a.capital);pf.append(z);taken.append(x.assign(slots=slots));led.append(y.assign(slots=slots))
    pd.DataFrame(pf).to_csv(out/'portfolio.csv',index=False);pd.concat(taken,ignore_index=True).to_csv(out/'executed.csv.gz',index=False);pd.concat(led,ignore_index=True).to_csv(out/'equity_book.csv.gz',index=False)
    files=['matrix.csv','entries.csv.gz','trades.csv.gz','portfolio.csv','executed.csv.gz','equity_book.csv.gz']
    if a.portfolio_grid:
        res=[]
        for h,items in gridtrades.items():
            if len(items)!=int((en.status=='OK').sum()):raise ValueError('Incomplete grid paths; no portfolio grid')
            for i,tp in enumerate(GRID):
                for j,sl in enumerate(GRID):
                    z=pd.DataFrame([dict(base,exit_ms=int(base['entry_ms']+du[i,j]*MIN),net_pct=float(ne[i,j])) for base,ne,du in items],columns=['event_id','symbol','signal_ms','entry_ms','priority','exit_ms','net_pct'])
                    for slots in range(1,11):p,_,_=portfolio(z,slots,a.capital);res.append(dict(p,tp_pct=tp,sl_pct=sl,horizon_min=h))
        pd.DataFrame(res).to_csv(out/'portfolio_grid.csv',index=False);files.append('portfolio_grid.csv')
    v32.write_json(out/'summary.json',dict(version=VERSION,kind='EVALUATION',phase='COMPLETE',prepared=str(prep.resolve()),prepared_sha256=v32.hashfile(prep/'summary.json'),parent=str(root.resolve()),parent_sha256=pl['parent_sha256'],rule=a.rule,mode=a.mode,context_screen=str(Path(a.context_screen).resolve()) if a.context_screen else None,population=a.population,cooldown=a.cooldown,selected=len(q),horizons=hs,portfolio_horizon=a.portfolio_horizon,tp=a.tp,sl=a.sl,capital=a.capital,fee_bps=fee,slip_bps=slip,symbols=pl['symbols'],entry_status=en.status.value_counts().to_dict(),reconciliation_policy=pl.get('reconciliation_policy','LEGACY_STRICT'),open_mismatch_entry_trades=int(tr.open_mismatch_at_entry.sum()),open_mismatch_path_trades=int(tr.open_mismatch_in_path.sum()),open_mismatch_entry_over_5bps_trades=int((tr.open_mismatch_entry_abs_bps>OPEN_REVIEW_BPS+1e-9).sum()),open_mismatch_path_over_5bps_trades=int((tr.open_mismatch_path_max_abs_bps>OPEN_REVIEW_BPS+1e-9).sum()),hashes={n:v32.hashfile(out/n) for n in files}));print('V33 EVALUATION COMPLETE',len(q),counts,flush=True)


def main():
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='cmd',required=True)
    s=sub.add_parser('screen');s.add_argument('--run',required=True);s.add_argument('--out',required=True)
    r=sub.add_parser('prepare');r.add_argument('--run',required=True);r.add_argument('--out',required=True);r.add_argument('--rules',nargs='+',choices=RULES,default=list(NEW));r.add_argument('--symbols');r.add_argument('--input-dir');r.add_argument('--max-new',type=int,default=0);r.add_argument('--early',action='store_true');r.add_argument('--upgrade-checkpoint',action='store_true')
    x=sub.add_parser('evaluate');x.add_argument('--prepared',required=True);x.add_argument('--out',required=True);x.add_argument('--rule',choices=RULES+('EARLY_INDEPENDENT',),default='NEW_C');x.add_argument('--mode',choices=('CONFIRM','RETEST','EARLY'),default='CONFIRM');x.add_argument('--population',choices=('ALL','UNSEEN_SYMBOLS'),default='UNSEEN_SYMBOLS');x.add_argument('--cooldown',type=int,choices=(-1,0,60,120,240),default=120);x.add_argument('--horizons',type=int,nargs='+',choices=HORIZONS,default=list(HORIZONS));x.add_argument('--portfolio-horizon',type=int,choices=HORIZONS,default=60);x.add_argument('--tp',type=float,default=5);x.add_argument('--sl',type=float,default=3.5);x.add_argument('--capital',type=float,default=10000);x.add_argument('--portfolio-grid',action='store_true');x.add_argument('--all-portfolio-horizons',action='store_true');x.add_argument('--context-screen')
    a=p.parse_args()
    if a.cmd=='screen':screen(a.run,a.out)
    elif a.cmd=='prepare':prepare(a)
    else:
        if not np.isfinite(a.capital) or a.capital<=0:raise ValueError('Capital >0')
        evaluate(a)
if __name__=='__main__':main()
