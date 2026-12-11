"""C.6.1: exact C5 opportunity replay and independent causal horizontal audit. Offline."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_portfolio_v168c5 import (VERSION as C5_VERSION, sha, write_json, load_parent, ordered_indices)
from engine.live.data.quant_features_tp_sl_v163 import ID, MINUTE as M, prepare, levels_for, execute
from engine.live.data.quant_features_execution_v164 import Executions, at_horizon
from engine.live.data.quant_features_pre_v165 import NUMERIC
from engine.live.data.rsi_pump_divergence_v2 import valid_ohlcv
from engine.live.data.rsi_market_history_v351 import load_symbol
VERSION='UQ_OPPORTUNITY_V168C61'
TFS=(3,5,15,30,60,120)
# population, C5 folder suffix, pattern, TF, profile, horizon, TP, SL magnitude, slots
SPECS=(('Triple 24','long3_m1','p_triple_24',3,'M1>=10',60,5,2,10),
       ('Exhaustion 24','long3_m1','p_exhaustion_24',3,'M1>=10',60,5,2,10),
       ('Triple Extreme 96','long3_m1','p_triple_extreme_96',3,'M1>=10',45,5,.25,1),
       ('CVD + Volume','long15','p_cvd_and_volume',15,'M1>=5',60,5,2,10),
       ('CVD Level Break 24','long15','p_cvd_level_break_24',15,'M1>=5',60,5,2,10),
       ('CVD Divergence','long3_m2','p_cvd_div',3,'M2>=99',60,5,2,10))
LEVEL_COLS=['method','level_tf','level_id','origin','known_ms','pivot1_ms','pivot2_ms','low','high','center','atr_birth']

def checked(root,m,rel):
    f=root/rel
    if sha(f)!=m['file_hashes'][rel]:raise ValueError('Hash mismatch '+str(f))
    return f

def read_study(path,source_hash):
    m=json.loads((path/'summary.json').read_text())
    if m['version']!=C5_VERSION or m['phase']!='COMPLETE' or (path/'RUNNING').exists() or m['source_sha256']!=source_hash:raise ValueError('C5 source mismatch '+str(path))
    checked(path,m,'plan.json')
    for name,digest in m['code_hashes'].items():
        if sha(Path(__file__).with_name(name))!=digest:raise ValueError('C5 code mismatch '+name)
    return m,pd.read_csv(checked(path,m,'finalists.csv'))

def bars(grid,origin,tf):
    """UTC aligned complete OHLCV, retaining invalid bins as NaNs; custom 120m supported."""
    offset=(-origin//M)%tf;n=max(0,(len(grid)-offset)//tf)
    w=grid[offset:offset+n*tf].reshape(n,tf,grid.shape[1]);a=np.full((n,6),np.nan)
    if n:
        ok=valid_ohlcv(w.reshape(-1,grid.shape[1])).reshape(n,tf).all(axis=1);g=w[ok]
        a[ok]=np.column_stack([g[:,0,0],g[:,:,1].max(1),g[:,:,2].min(1),g[:,-1,3],g[:,:,4].sum(1),g[:,:,5].sum(1)])
    return a,origin+(offset+(np.arange(n)+1)*tf)*M

def segments(a):
    good=valid_ohlcv(a);return good,np.cumsum(~good)

def independent_levels(a,ends,tf):
    """Strict 3+3 pivots, two anchors >=4 and <=80 bars apart, fixed 0.20% tolerance.
    Frozen band halfwidth max(0.15% center, half anchor gap). TTL 160 complete bars.
    Independent of HLL code and ATR calibration. No future confirmation or gap bridge.
    """
    good,seg=segments(a);out=[];piv={'HIGH':[],'LOW':[]};previous=-1
    for i in range(6,len(a)):
        if not good[i]:piv={'HIGH':[],'LOW':[]};previous=-1;continue
        if seg[i]!=previous:piv={'HIGH':[],'LOW':[]};previous=seg[i]
        if not good[i-6:i+1].all():continue
        j=i-3
        for kind,col,sign in [('HIGH',1,1),('LOW',2,-1)]:
            x=a[j,col];other=a[np.r_[j-3:j,j+1:j+4],col]
            if not np.all(sign*x>sign*other):continue
            old=[(k,p) for k,p in piv[kind] if j-k<=80];piv[kind]=old
            match=[(abs(p-x),k,p) for k,p in old if j-k>=4 and abs(p-x)<=.002*x]
            if match:
                _,k,p=min(match);c=(p+x)/2;w=max(c*.0015,abs(x-p)/2)
                # Prior 14 complete bars for evaluation scale only; not detector input.
                atr=atr_at(a,i)
                out.append(dict(method='INDEPENDENT',level_tf=tf,level_id=f'I{tf}:{kind}:{ends[k]}:{ends[j]}',origin=kind,known_ms=int(ends[i]),pivot1_ms=int(ends[k]-tf*M),pivot2_ms=int(ends[j]-tf*M),low=c-w,high=c+w,center=c,atr_birth=atr,segment=int(seg[i]),last_ms=int(ends[i]+160*tf*M)))
            piv[kind].append((j,x))
    return out

def atr_at(a,i):
    if i<14 or not valid_ohlcv(a[i-14:i+1]).all():return np.nan
    x=a[i-13:i+1];p=a[i-14:i,3];v=np.maximum(x[:,1]-x[:,2],np.maximum(abs(x[:,1]-p),abs(x[:,2]-p))).mean()
    return float(v) if v>0 else np.nan

def native_levels(symbol,a,ends):
    import horizontal_level_lifecycle_v21 as hll
    good,seg=segments(a)
    f=pd.DataFrame(a[good],columns=['open','high','low','close','volume','quoteVolume']);f['timestamp']=ends[good]-30*M
    # Same lifetime configuration as C1, individual native bands, not merged hierarchy zones.
    forms,_,last,_=hll.scan_symbol(symbol,f,hll.Config(max_age_bars=2880,max_active_per_origin=35),'UQ_C61_RECON_30M')
    end={v['level_id']:v for v in last};out=[]
    for v in forms:
        k=int(np.searchsorted(ends,v['formation_closed_ts']));e=end[v['level_id']]
        out.append(dict(method='HLL_NATIVE',level_tf=30,level_id=v['level_id'],origin=v['origin'],known_ms=int(v['formation_closed_ts']),pivot1_ms=int(v['first_pivot_open_ts']),pivot2_ms=int(v['second_pivot_open_ts']),low=v['zone_low'],high=v['zone_high'],center=v['center'],atr_birth=v['atr_at_formation'],segment=int(seg[k]),last_ms=int(e['end_closed_ts'])))
    return out

def nearest(levels,a,ends,t,price):
    """As-of closed TF boundary. Origin is not assumed to determine present role."""
    i=int(np.searchsorted(ends,t,side='right')-1)
    if i<0 or not valid_ohlcv(a[i:i+1])[0]:return [],'UNKNOWN',np.nan
    good,seg=segments(a);atr=atr_at(a,i)
    if not np.isfinite(atr) or i<31 or not good[i-31:i+1].all():return [],'UNKNOWN',atr
    active=[v for v in levels if v['known_ms']<=ends[i]<=v['last_ms'] and v['segment']==seg[i]]
    chosen=[]
    for role,eligible,key in [('SUPPORT',[v for v in active if v['high']<price],lambda v:(price-v['high'],-v['known_ms'],v['level_id'])),('RESISTANCE',[v for v in active if v['low']>price],lambda v:(v['low']-price,-v['known_ms'],v['level_id'])),('INSIDE',[v for v in active if v['low']<=price<=v['high']],lambda v:(abs(v['center']-price),-v['known_ms'],v['level_id']))]:
        if eligible:chosen.append(dict(min(eligible,key=key),role=role))
    return chosen,'OK',atr

def response(grid,origin,entry,period_end,level,atr):
    """Fixed independent POST protocol: 45m touch search + next 15m reaction.
    Touch candle excluded from reaction; both barriers in one minute => ambiguous.
    """
    out=dict(response='UNKNOWN',touch_ms=np.nan,reaction_ms=np.nan)
    if level['role']=='INSIDE':return dict(out,response='INSIDE_AT_SIGNAL')
    if not np.isfinite(atr) or atr<=0 or (entry-origin)%M or entry+60*M>period_end:return out
    i=(entry-origin)//M;w=grid[max(i,0):max(i,0)+60]
    if i<0 or len(w)!=60 or not valid_ohlcv(w).all():return out
    lo,hi=level['low'],level['high'];support=level['role']=='SUPPORT'
    for j,b in enumerate(w[:45]):
        # Open beyond opposite edge: cannot infer crossing path.
        if (support and b[0]<lo) or (not support and b[0]>hi):return dict(out,response='GAP_THROUGH',reaction_ms=entry+j*M)
        if b[2]<=hi and b[1]>=lo:
            out['touch_ms']=entry+j*M
            for k,c in enumerate(w[j+1:j+16],j+1):
                if support: defend=c[1]>=hi+.5*atr;broken=c[2]<=lo-.5*atr
                else:defend=c[2]<=lo-.5*atr;broken=c[1]>=hi+.5*atr
                if defend or broken:return dict(out,response='AMBIGUOUS' if defend and broken else 'DEFENSE' if defend else 'BREAK',reaction_ms=entry+k*M)
            return dict(out,response='UNRESOLVED')
    return dict(out,response='NO_TOUCH')

def replay(paths,frame,pat,h,tp,sl,k,cfg,reference):
    w=at_horizon(paths,h);mask=frame[pat].eq(1).to_numpy();rows=[];recon=[]
    for period in ('dev','check'):
        ix=ordered_indices(paths,mask&frame.periodo.eq(period).to_numpy(),cfg['order'])
        d=execute(w,w.levels.tolist().index(tp),w.levels.tolist().index(sl),cfg['fee'],cfg['slip'],detail=True).iloc[ix].reset_index(drop=True)
        metrics,ledger=Executions(d).account(np.arange(len(d)),k,True,detail=True);d=d.join(ledger)
        for a,b in [('retorno_cuenta_pct','return_pct'),('drawdown_cierres_pct','dd_close_pct'),('operaciones','trades'),('sin_cupo','skipped_capacity'),('simbolo_ocupado','skipped_symbol')]:
            if not np.isclose(metrics[a],reference[b+'_'+period],rtol=0,atol=1e-8):raise ValueError(f'C5 replay mismatch {pat} {period} {a}: {metrics[a]} vs {reference[b+"_"+period]}')
        d['simultaneous']=d.groupby('entry_ms').entry_ms.transform('size');rows.append(d)
        recon.append(dict(periodo=period,**metrics))
    return pd.concat(rows,ignore_index=True),recon

def summary_levels(z):
    rows=[]
    for keys,g in z.groupby(['population','periodo','method','level_tf','role','distance_bin'],dropna=False):
        known=~g.response.isin(['UNKNOWN','INSIDE_AT_SIGNAL']);touch=g.response.isin(['DEFENSE','BREAK','AMBIGUOUS','UNRESOLVED']);n=int(touch.sum())
        by_event=g.loc[touch].assign(defended=lambda x:x.response.eq('DEFENSE').astype(float)).groupby('entry_ms').defended.mean()
        rows.append(dict(zip(['population','periodo','method','level_tf','role','distance_bin'],keys))|dict(n=len(g),evaluable=int(known.sum()),unknown=int(g.response.eq('UNKNOWN').sum()),touches=n,gap_through=int(g.response.eq('GAP_THROUGH').sum()),defenses=int(g.response.eq('DEFENSE').sum()),breaks=int(g.response.eq('BREAK').sum()),ambiguous=int(g.response.eq('AMBIGUOUS').sum()),unresolved=int(g.response.eq('UNRESOLVED').sum()),touch_pct=100*n/known.sum() if known.sum() else np.nan,defense_pct=100*g.response.eq('DEFENSE').sum()/n if n else np.nan,defense_event_pct=100*by_event.mean() if len(by_event) else np.nan,events=g.entry_ms.nunique(),touch_events=len(by_event),assets=g.symbol.nunique(),days=g.entry_ms.floordiv(86400000).nunique()))
    return pd.DataFrame(rows,columns=['population','periodo','method','level_tf','role','distance_bin','n','evaluable','unknown','touches','gap_through','defenses','breaks','ambiguous','unresolved','touch_pct','defense_pct','defense_event_pct','events','touch_events','assets','days'])

def paired_levels(z):
    """Paired geometry and outcome, not independent trials. Real vs shifted control;
    HLL vs independent at the same 30m signal and role. No significance claims.
    """
    keys=['op_id','population','periodo','symbol','entry_ms','level_tf','role']
    fields=['low','high','distance_atr','response','level_id']
    rows=[]
    for a,b in [('INDEPENDENT','INDEPENDENT_SHIFT'),('HLL_NATIVE','HLL_NATIVE_SHIFT'),('HLL_NATIVE','INDEPENDENT')]:
        left=z[z.method.eq(a)&z.role.ne('INSIDE')][keys+fields];right=z[z.method.eq(b)&z.role.ne('INSIDE')][keys+fields]
        q=left.merge(right,on=keys,suffixes=('_a','_b'),validate='one_to_one')
        if q.empty:continue
        q['comparison']=a+' vs '+b
        q['overlap']=np.maximum(0,np.minimum(q.high_a,q.high_b)-np.maximum(q.low_a,q.low_b))
        q['iou']=q.overlap/(np.maximum(q.high_a,q.high_b)-np.minimum(q.low_a,q.low_b))
        q['distance_diff_atr']=q.distance_atr_b-q.distance_atr_a
        q['distance_comparable']=q.distance_diff_atr.abs().le(.25)
        rows.append(q)
    cols=keys+[c+'_'+v for c in fields for v in ('a','b')]+['comparison','overlap','iou','distance_diff_atr','distance_comparable']
    return pd.concat(rows,ignore_index=True) if rows else pd.DataFrame(columns=cols)


def paired_summary(q):
    rows=[]
    for keys,g in q.groupby(['population','periodo','comparison','level_tf','role']):
        touch_states=['DEFENSE','BREAK','AMBIGUOUS','UNRESOLVED']
        valid=~g.response_a.eq('UNKNOWN')&~g.response_b.eq('UNKNOWN')
        a=g.response_a.isin(touch_states);b=g.response_b.isin(touch_states);both=g[valid&a&b]
        d=both.assign(diff=both.response_a.eq('DEFENSE').astype(float)-both.response_b.eq('DEFENSE').astype(float))
        event=d.groupby('entry_ms')['diff'].mean();days=event.groupby(event.index//86400000).mean()
        comparable=d[d.distance_comparable];ce=comparable.groupby('entry_ms')['diff'].mean()
        rows.append(dict(zip(['population','periodo','comparison','level_tf','role'],keys))|dict(pairs=len(g),evaluable=int(valid.sum()),overlap_pairs=int(g.iou.gt(0).sum()),median_iou=g.iou.median(),median_distance_diff_atr=g.distance_diff_atr.median(),touch_a=int((valid&a).sum()),touch_b=int((valid&b).sum()),both_touched=len(both),defenses_a=int(both.response_a.eq('DEFENSE').sum()),defenses_b=int(both.response_b.eq('DEFENSE').sum()),defense_diff_event_pp=100*event.mean(),event_count=len(event),distance_comparable_pairs=int(g.distance_comparable.sum()),comparable_both_touched=len(comparable),comparable_event_diff_pp=100*ce.mean(),day_count=len(days),positive_days=int(days.gt(0).sum()),negative_days=int(days.lt(0).sum())))
    return pd.DataFrame(rows)


def trade_structure(ops,z,cov):
    """Room is PRE distance to nearest distinct favorable/adverse band; no level != infinite room."""
    w=z[z.method.isin(['INDEPENDENT','HLL_NATIVE'])&z.role.ne('INSIDE')].pivot(index=['op_id','method','level_tf'],columns='role',values='distance_pct').reset_index()
    for c in ['SUPPORT','RESISTANCE']:
        if c not in w:w[c]=np.nan
    r=cov.merge(w,on=['op_id','method','level_tf'],how='left',validate='one_to_one').merge(ops[['op_id','direction','decision','neto_pct']],on='op_id',validate='many_to_one')
    r['room_fav_pct']=np.where(r.direction.eq('LONG'),r.RESISTANCE,r.SUPPORT);r['room_adv_pct']=np.where(r.direction.eq('LONG'),r.SUPPORT,r.RESISTANCE)
    r['room_bin']=pd.cut(r.room_fav_pct,[-np.inf,.25,.5,1,2,np.inf],labels=['<=0.25','0.25–0.5','0.5–1','1–2','>2']).astype(object).fillna('UNKNOWN')
    summaries=[]
    for keys,g in r.groupby(['population','periodo','method','level_tf','room_bin','decision']):
        v=g.groupby('entry_ms').neto_pct.mean();summaries.append(dict(zip(['population','periodo','method','level_tf','room_bin','decision'],keys))|dict(n=len(g),events=len(v),assets=g.symbol.nunique(),net_mean_pct=g.neto_pct.mean(),net_event_mean_pct=v.mean(),win_pct=100*g.neto_pct.gt(0).mean()))
    return r,pd.DataFrame(summaries)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    root=Path(a.run).resolve();out=Path(a.out).resolve();m=json.loads((root/'summary.json').read_text());source_hash=sha(root/'summary.json')
    if m['version']!='UQ_CONFLUENCE_V16' or m['phase']!='COMPLETE' or (root/'RUNNING').exists() or sha(root/'plan.json')!=m['plan_sha256']:raise ValueError('Invalid source')
    studies={s:read_study(root.parent/('nov30_portfolio_v168c5_'+s),source_hash) for s in set(x[1] for x in SPECS)}
    par=next(v for v in m['parents'] if v['name']=='nov30_full_recovered_v11');patterns=list(dict.fromkeys(x[2] for x in SPECS));profiles=list(dict.fromkeys(x[4] for x in SPECS))
    parent,frame=load_parent(root,m,par,[3,15],['LONG'],profiles,patterns)
    # Additional strictly PRE fields from source shards already hash-verified by load_parent.
    extras=[]
    for symbol in frame.symbol.unique():
        rel=f"cases/{par['name']}/{symbol}.csv.gz";f=checked(root,m,rel)
        z=pd.read_csv(f,usecols=lambda c:c in set(ID)-{'periodo'} or c in NUMERIC or c in ('flow_status','base_ms','anchor_ms','h2_ms','valley_ms','h1_ms','h1_close_ms','h2_close_ms','h2_vs_h1_volume','impulse2_vs_impulse1_volume','cvd_h2_minus_h1','pb_aligned_delta_pct','h1_poc_rel','h2_vs_h1_aligned_delta_change','move_pct','height_atr','extension_pct','pullback_ratio'))
        extras.append(z)
    pre=pd.concat(extras,ignore_index=True);joinid=[c for c in ID if c!='periodo'];pre=pre.drop(columns=[c for c in pre if c in frame and c not in joinid]);frame=frame.merge(pre,on=joinid,how='left',validate='one_to_one')
    dataset=Path(parent['dataset']);dp=json.loads((dataset/'plan.json').read_text());end={'dev':min(m['end_ms'],parent['development_end_ms']),'check':min(m['end_ms'],parent['end_ms'])}
    def loader(s):
        g,meta=load_symbol(dataset,dp,s)
        if meta['sha256']!=parent['source_hashes'][s]:raise ValueError('History hash mismatch '+s)
        return g,dp['origin_ms'],valid_ohlcv(g)
    out.mkdir();(out/'RUNNING').touch();all_rows=[];recons=[];exclusions=[]
    for name,study,pat,tf,profile,h,tp,sl,k in SPECS:
        sm,fin=studies[study];cfg=sm['config'];hz=sm['horizons'];sel=fin[fin.pattern.eq(pat)&fin.tf.eq(tf)&fin.profile.eq(profile)&fin.direction.eq('LONG')&fin.run.eq(par['name'])&fin.exit_min.eq(h)&fin.tp_pct.eq(tp)&fin.sl_pct.eq(sl)&fin.slots.eq(k)]
        if len(sel)!=1:raise ValueError('C5 reference missing or ambiguous '+name)
        f=frame[frame.tf.eq(tf)&frame['cohort_'+profile].eq(True)].copy();paths=prepare(f[ID],max(hz),levels_for(cfg['step']),loader,end,close_at=hz)
        j=paths.cases[ID].merge(f,on=ID,validate='one_to_one',how='left');from engine.live.data.quant_features_portfolio_v168c5 import PRE_ORDER
        for field,_ in PRE_ORDER.values():paths.cases[field]=j[field].to_numpy()
        d,r=replay(paths,j,pat,h,tp,sl,k,cfg,sel.iloc[0]);d=d.merge(j,on=ID,validate='one_to_one');d=d.assign(population=name,pattern=pat,profile=profile,tp_pct=tp,sl_pct=sl,exit_min=h,slots=k,run=par['name']);all_rows.append(d);recons.extend([dict(population=name,**v) for v in r]);exclusions.append(paths.excluded.merge(f.loc[f[pat].eq(1),ID],on=ID,validate='one_to_one').assign(population=name));print('C61 REPLAY',name,len(d),flush=True)
    ops=pd.concat(all_rows,ignore_index=True);ops['op_id']=np.arange(len(ops));op_levels=[];coverage=[]
    # Save PRE and outcomes separately (linked by op_id); full ledger remains inspectable.
    postcols=['op_id','entry_price','exit_price','resultado','bruto_pct','coste_pct','neto_pct','exit_bar_open_ms','capital_libre_ms','decision','cupo','capital_asignado','aporte_neto']
    for s,g in ops.groupby('symbol',sort=False):
        grid,origin,_=loader(s);last=int(g.close_ms.max());tables=[]
        for tf in TFS:
            x,e=bars(grid,origin,tf);use=e<=last;x,e=x[use],e[use];tables.append(('INDEPENDENT',tf,x,e,independent_levels(x,e,tf)))
            if tf==30:tables.append(('HLL_NATIVE',tf,x,e,native_levels(s,x,e)))
        for t,gg in g.groupby('close_ms',sort=False):
            i=(int(t)-origin)//M-1
            if i<0 or i>=len(grid) or not valid_ohlcv(grid[i:i+1])[0]:raise ValueError('Invalid signal close')
            price=grid[i,3]
            for method,tf,x,e,levels in tables:
                selected,status,atr=nearest(levels,x,e,int(t),price)
                for op in gg.itertuples():
                    base=dict(op_id=op.op_id,population=op.population,periodo=op.periodo,symbol=s,entry_ms=op.entry_ms,close_ms=int(t),method=method,level_tf=tf)
                    coverage.append(dict(base,status=status,nearest_count=len(selected),support_found=any(v['role']=='SUPPORT' for v in selected),resistance_found=any(v['role']=='RESISTANCE' for v in selected),inside_found=any(v['role']=='INSIDE' for v in selected),signal_price=price,atr_asof=atr))
                    for lv in selected:
                        for control in (False,True):
                            if control and lv['role']=='INSIDE':continue
                            v=dict(lv)
                            if control:
                                if not np.isfinite(atr):continue
                                shift=.5*atr*(-1 if v['role']=='SUPPORT' else 1)
                                for c in ('low','high','center'):v[c]+=shift
                                if v['low']<=0:continue
                                v['method']=method+'_SHIFT';v['level_id']+=':shift'
                            dist=max(v['low']-price,price-v['high'],0);ratio=dist/atr if np.isfinite(atr) and atr>0 else np.nan
                            row=dict(base,**{c:v[c] for c in LEVEL_COLS if c not in base},role=v['role'],signal_price=price,atr_asof=atr,distance_pct=100*dist/price,distance_atr=ratio,distance_bin='UNKNOWN' if not np.isfinite(ratio) else '0–0.5' if ratio<=.5 else '0.5–1' if ratio<=1 else '1–2' if ratio<=2 else '>2')
                            row['method']=v['method'];row.update(response(grid,origin,op.entry_ms,end[op.periodo],v,atr));op_levels.append(row)
        print('C61 HORIZONTAL',s,flush=True)
    z=pd.DataFrame(op_levels,columns=['op_id','population','periodo','symbol','entry_ms','close_ms',*LEVEL_COLS,'role','signal_price','atr_asof','distance_pct','distance_atr','distance_bin','response','touch_ms','reaction_ms']);cov=pd.DataFrame(coverage)
    ops.drop(columns=[c for c in postcols if c!='op_id']).to_csv(out/'pre.csv.gz',index=False,compression='gzip');ops[postcols].to_csv(out/'ledger.csv.gz',index=False,compression='gzip');z.to_csv(out/'levels.csv.gz',index=False,compression='gzip');cov.to_csv(out/'level_coverage.csv.gz',index=False,compression='gzip');summary_levels(z).to_csv(out/'level_stats.csv',index=False);pd.DataFrame(recons).to_csv(out/'reconciliation.csv',index=False);pd.concat(exclusions).to_csv(out/'exclusions.csv',index=False)
    # Descriptive PRE feature audit executed vs omitted (no fit/selection).
    diag=[]
    for (pop,period),g in ops.groupby(['population','periodo']):
        for c in [*NUMERIC,'simultaneous']:
            if c not in g:continue
            for state,q in g.groupby(g.decision.eq('Ejecutada')):
                v=pd.to_numeric(q[c],errors='coerce').replace([np.inf,-np.inf],np.nan);diag.append(dict(population=pop,periodo=period,executed=bool(state),feature=c,n=len(q),known=int(v.notna().sum()),median=v.median(),mean=v.mean(),net_mean_pct=q.neto_pct.mean()))
    pd.DataFrame(diag).to_csv(out/'pre_diagnostics.csv',index=False)
    paired=paired_levels(z);paired.to_csv(out/'paired_levels.csv.gz',index=False,compression='gzip');paired_summary(paired).to_csv(out/'paired_stats.csv',index=False)
    rooms,room_stats=trade_structure(ops,z,cov);rooms.to_csv(out/'room.csv.gz',index=False,compression='gzip');room_stats.to_csv(out/'room_stats.csv',index=False)
    # Keep day-level counts to expose concentration; no IID confidence intervals.
    daily=z.copy();daily['utc_day']=pd.to_datetime(daily.entry_ms,unit='ms',utc=True).dt.strftime('%Y-%m-%d');daily.groupby(['population','periodo','method','level_tf','role','utc_day','response']).size().rename('n').reset_index().to_csv(out/'level_daily.csv',index=False)

    write_json(out/'summary.json',dict(version=VERSION,phase='COMPLETE',source=str(root),source_sha256=source_hash,dataset=str(dataset),dataset_plan_sha256=sha(dataset/'plan.json'),source_hashes={s:parent['source_hashes'][s] for s in ops.symbol.unique()},study_hashes={s:sha(root.parent/('nov30_portfolio_v168c5_'+s)/'summary.json') for s in studies},specs=SPECS,horizontal_protocol=dict(independent_tfs=TFS,left=3,right=3,min_separation=4,max_separation=80,tolerance_pct=.2,half_width_pct=.15,ttl_bars=160,native_tf=30,native_ttl_bars=2880,native_max_active_per_origin=35,min_contiguous_bars=32,post_touch_minutes=45,post_reaction_minutes=15,barrier_atr=.5,shift_atr=.5,levels_per_role=1),opportunities=len(ops),level_records=len(z),file_hashes={f.name:sha(f) for f in out.iterdir() if f.is_file() and f.name!='RUNNING'},code_hashes={Path(__file__).name:sha(Path(__file__)), 'horizontal_level_lifecycle_v21.py':sha(Path(__file__).resolve().parents[3]/'horizontal_level_lifecycle_v21.py'), 'horizontal_breakout_lab.py':sha(Path(__file__).resolve().parents[3]/'horizontal_breakout_lab.py')},mode='EXPLORATORY_REUSED_NOVEMBER'))
    (out/'RUNNING').unlink();print('UQ168C61_COMPLETE',flush=True)

if __name__=='__main__':main()
