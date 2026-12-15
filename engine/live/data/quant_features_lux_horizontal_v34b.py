"""V3.4B: offline confirmed LONG research. Read-only parents, audited local exports.
All leverage results are book-equity approximations, not exchange liquidation models.
"""
import argparse, hashlib, json, os, shutil, tempfile, zipfile
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v34 as v
VERSION='UQ_LUX_V34B'
ROOT=Path('reports/quant_features_v1/lux_v34b_102d')
MONTHS=('sep','oct','nov','dec')
LABELS=dict(zip(MONTHS,('Septiembre','Octubre','Noviembre','Diciembre 1–11')))
HORIZONS=(1,3,5,10,15,20,30,45,60,90,120,240)
RULES=tuple(v.RULES['LONG'])+('B_BREADTH_PRE50','B_RANGE_RATIO_2H_LE1','B_BASE_3_4_6','B_SIGNAL_LE3')
ADV=RULES[9:]
NAMES=dict(zip(RULES,('ALL','VOL4','AGE24','BASE3','AGE24 + BASE3','CONTRACTION','RECLAIM','CONTINUATION','OTHER','LONG A','LONG B','LONG C','B-BREADTH50','B-COMPRESSION2H','B-BASE 3/4/6H','B-RUPTURE3')))
DESCRIPTIONS=dict(zip(RULES,('Todas las activaciones confirmadas.','Volumen relativo ≥4x.','VOL4 y horizontal conocido durante al menos 24h.','VOL4 y rango PRE 6h ≤3%.','VOL4, edad ≥24h y rango PRE 6h ≤3%.','Contracción previa y volumen elevado.','Recuperación estructural y volumen elevado.','Continuación estructural y volumen elevado.','Contexto previo no alcista, sin reclaim, volumen elevado.','OTHER con volumen >6x y ≤20x.','A con ruptura >2% y ≤4%.','A con mayor base de 3, 4 o 6h, rango máximo 3%.','B con participación alcista PRE 6h ≥50%, al cierre anterior.','B con ratio de rango PRE 2h ≤1 frente a las 2h precedentes.','B con mayor base de 3, 4 o 6h (rango máximo 3%).','B con ruptura ≤3%; exploratoria.')))
CANDIDATES={'Compression 30m':('B_RANGE_RATIO_2H_LE1',30,5.,4.25,2,5),'Compression 120m':('B_RANGE_RATIO_2H_LE1',120,4.75,4.25,2,5),'Compression 240m':('B_RANGE_RATIO_2H_LE1',240,4.,4.25,1,2),'B original x5':('NEW_B',120,4.75,4.25,2,5),'B original x10':('NEW_B',120,4.75,4.25,2,10),'B robusta anterior':('NEW_B',120,4.,4.25,3,4),'Breadth50 120m':('B_BREADTH_PRE50',120,4.75,4.25,2,5),'Base 120m':('B_BASE_3_4_6',120,4.75,4.25,2,5)}
DEFAULTS=('/tmp/UQ_LUX_91D_ABC_EXECUTION_1M_240M.zip','/tmp/UQ_LUX_91D_16_RULES_DETAIL.zip','/tmp/UQ_LUX_DEC_11D_ABC_EXECUTION_1M_240M.zip','/tmp/UQ_LUX_DEC_11D_16_RULES_DETAIL.zip')
FILES=('events.csv.gz','minutes.csv.gz','bars30.csv.gz','screen.csv.gz')

def require(ok,msg):
    if not ok:raise ValueError(msg)
def sha(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()
def read(z,n):return pd.read_csv(z.open(n),float_precision='round_trip')
def validate_pair(execution,detail):
    with zipfile.ZipFile(execution) as z,zipfile.ZipFile(detail) as d:
        require(z.testzip() is None and d.testzip() is None,'ZIP corrupto')
        a=json.loads(z.read('audit.json')); plan=a['plan']; require(a['phase']=='COMPLETE' and a['blocked']==0 and plan['horizon_min']==240 and plan['input_sha256']==sha(detail),'Auditoría incompleta o detalle distinto')
        e,b,p,s=read(z,'events.csv'),read(z,'minutes.csv'),read(z,'bars30.csv'),read(d,'screen_16_rules.csv')
        months=plan['months']; original=pd.concat([read(d,m+'/abc_events.csv').assign(month=m) for m in months],ignore_index=True)
        pd.testing.assert_frame_equal(e.sort_values('event_id').reset_index(drop=True),original[e.columns].sort_values('event_id').reset_index(drop=True),check_exact=False,rtol=1e-12,atol=1e-12)
        ad={x['event_id']:x for x in a['events']}; ids=set(e.event_id)
        require(len(e)==len(ids)==len(ad)==len(a['events']) and ids==set(b.event_id)==set(p.event_id)==set(ad),'Identidades incompletas o duplicadas')
        require(len(b)==240*len(e) and len(p)==8*len(e),'Cobertura incorrecta')
        require(e.event_id.eq(e.symbol+':'+e.signal_ms.astype(str)).all() and (e.signal_ms-e.asof_ms==1800000).all() and (e.focus_first_seen_ms<=e.asof_ms).all() and (e.focus_last_seen_ms<=e.asof_ms).all(),'Disponibilidad causal inválida')
        for r,cond in zip(ADV[3:],(e.breadth_up_6h_pct_prev.ge(50),e.range_ratio_2h.le(1),e.base_hours_3pct.isin([3,4,6]),e.signal_return_pct.le(3))):require(e['selected_'+r].eq(e.selected_NEW_B & cond).all(),'Filtro no coincide: '+r)
        for m,pl in months.items():
            sub=e[e.month==m];require(len(sub)==pl['abc_unique'] and sub.signal_ms.between(pl['start_ms'],pl['end_ms']-1).all(),'Período incorrecto '+m)
            for r in ADV:require(int(sub['selected_'+r].sum())==pl['rules'][r]['full'],'Cantidad de señales incorrecta '+r)
        require(set(s.month)==set(months) and set(s.rule)==set(RULES) and not s.duplicated(['month','rule','sample','horizon_min']).any(),'Screen inválido')
        for q in (b,p):
            require(not q.duplicated(['event_id','close_ms']).any(),'Velas repetidas')
            cols=['open','high','low','close','volume','quote_volume'];require(np.isfinite(q[cols]).all().all() and (q[cols[:4]]>0).all().all() and (q[cols[4:]]>=0).all().all() and (q.high>=q[['open','low','close']].max(axis=1)).all() and (q.low<=q[['open','high','close']].min(axis=1)).all(),'OHLCV inválido')
        require(not b.drop(columns=['month','event_id']).drop_duplicates().duplicated(['symbol','close_ms']).any(),'Precios distintos en ventanas solapadas')
        bg=b.groupby('event_id');pg=p.groupby('event_id');diff=[]
        for x in e.itertuples(index=False):
            w=bg.get_group(x.event_id).sort_values('close_ms');q=pg.get_group(x.event_id).sort_values('close_ms');t=int(x.signal_ms)
            require(np.array_equal(w.close_ms,t+60000*np.arange(1,241)) and np.array_equal(q.close_ms,t+1800000*np.arange(1,9)) and w.symbol.eq(x.symbol).all() and q.symbol.eq(x.symbol).all() and w.month.eq(x.month).all() and q.month.eq(x.month).all(),'Ventana inválida '+x.event_id)
            n=0
            for j in range(8):
                ww=w.iloc[j*30:(j+1)*30];qq=q.iloc[j];vals=[ww.open.iloc[0],ww.high.max(),ww.low.min(),ww.close.iloc[-1],ww.quote_volume.sum()];fields=['open','high','low','close','quote_volume'];bad=[f for f,val in zip(fields,vals) if not np.isclose(val,qq[f],rtol=1e-5 if f=='quote_volume' else 1e-8,atol=1e-5 if f=='quote_volume' else 1e-12)]
                if bad:
                    require(bad==['open'] and max(ww.low.min(),qq.low)<=min(vals[0],qq.open)<=max(vals[0],qq.open)<=min(ww.high.max(),qq.high),'Discrepancia bloqueante '+x.event_id)
                    n+=1;diff.append(dict(event_id=x.event_id,close_ms=int(qq.close_ms),bps=float(10000*(vals[0]/qq.open-1))))
            rec=ad[x.event_id]['reconciliation'];require(ad[x.event_id]['validated'] and rec['blocking_mismatch']==0 and rec['missing_groups']==0 and rec['matched']+rec['accepted_open_only']==8 and n==rec['accepted_open_only'],'Auditoría distinta '+x.event_id)
        return e,b,p,s,dict(months=months,events=len(e),groups=len(p),open_differences=diff,execution_sha256=sha(execution),detail_sha256=sha(detail))

def prepare(out,paths):
    out=Path(out);require(not out.exists(),'Destino existente: elegí otro --out para preservar resultados')
    out.parent.mkdir(parents=True,exist_ok=True);tmp=Path(tempfile.mkdtemp(prefix='.v34b_',dir=out.parent))
    try:
        parts=[validate_pair(*paths[:2]),validate_pair(*paths[2:])];months={m:x for p in parts for m,x in p[4]['months'].items()};require(set(months)==set(MONTHS),'Se requieren cuatro períodos')
        require(len(set(m for p in parts for m in p[4]['months']))==sum(len(p[4]['months']) for p in parts),'Períodos repetidos')
        for i,name in enumerate(FILES):
            q=pd.concat([x[i] for x in parts],ignore_index=True);q.to_csv(tmp/name,index=False,compression='gzip')
        e=pd.concat([x[0] for x in parts]);require(e.event_id.is_unique,'Eventos cruzados duplicados')
        manifest=dict(version=VERSION,phase='COMPLETE',months=months,events=len(e),population='UNSEEN_SYMBOLS',cooldown_min=120,mode='CONFIRM',horizon_min=240,audits=[x[4] for x in parts],hashes={n:sha(tmp/n) for n in FILES})
        (tmp/'summary.json').write_text(json.dumps(manifest,indent=2));tmp.rename(out);return manifest
    finally:
        if tmp.exists():shutil.rmtree(tmp)

def load(root):
    root=Path(root);m=json.loads((root/'summary.json').read_text());require(m['version']==VERSION and m['phase']=='COMPLETE','Dataset no finalizado')
    for n in FILES:require(sha(root/n)==m['hashes'][n],'Hash incorrecto '+n)
    return m,*(pd.read_csv(root/n,float_precision='round_trip') for n in FILES)

def select(e,months,rules,sample='FULL',purge=False,horizon=240):
    require(set(rules)<=set(ADV) and bool(rules),'Sin cobertura 1m para esa familia')
    q=e[e.month.isin(months)&e[['selected_'+r for r in rules]].any(axis=1)].copy()
    if sample!='FULL':
        require(sample in ('OLD','NEW'),'Muestra inválida');q=q[q['sample'].eq({'OLD':'OLD_1_15','NEW':'NEW_16_END'}[sample])]
        if purge and sample=='OLD':
            # Exclude prior signals whose maximum possible path touches the NEW sample.
            cut=q.month.map({m:int(pd.Timestamp(f'2026-{i:02d}-16',tz='UTC').value//1000000) for m,i in zip(MONTHS[:3],(9,10,11))});q=q[q.signal_ms+horizon*60000<=cut]
    return q.sort_values(['signal_ms','volume_ratio','symbol','event_id'],ascending=[True,False,True,True])

def trades(e,b,h,tp,sl,fee=4.,slip=1.,stress=10.):
    require(h in HORIZONS and tp in v.GRID and sl in v.GRID and min(fee,slip,stress)>=0,'Configuración inválida')
    i,j=int(tp*4)-1,int(sl*4)-1;g=b[b.event_id.isin(e.event_id)].groupby('event_id');rows=[]
    for x in e.itertuples(index=False):
        w=g.get_group(x.event_id).sort_values('close_ms');p=v.path(w,int(x.signal_ms),60000,h,'LONG');require(p is not None and p[1]==h,'Ventana incompleta')
        r,_,sr,du,amb,why,px=v.grid(p,h,'LONG',fee,slip,stress)
        rows.append(dict(event_id=x.event_id,symbol=x.symbol,month=x.month,side='LONG',signal_ms=int(x.signal_ms),entry_ms=int(x.signal_ms),exit_ms=int(x.signal_ms)+int(du[i,j])*60000,priority=float(x.volume_ratio),entry_price=p[0],exit_price=px[i,j],net_pct=r[i,j],stress_net_pct=sr[i,j],reason=why[i,j],ambiguous=bool(amb[i,j]),duration_min=int(du[i,j])))
    return pd.DataFrame(rows,columns=['event_id','symbol','month','side','signal_ms','entry_ms','exit_ms','priority','entry_price','exit_price','net_pct','stress_net_pct','reason','ambiguous','duration_min'])

def simulate(t,slots,lev,capital=1000.,stress=False,compound=True):
    require(lev in range(1,11),'Leverage fuera del modelo x1–x10')
    q=t.copy();q['underlying_net_pct']=q['stress_net_pct' if stress else 'net_pct'];q['net_pct']=q.underlying_net_pct*lev
    require((q.net_pct>-100).all(),'Retorno de margen ≤−100%; modelo de liquidación requerido. No se omiten trades para salvar el resultado.')
    result,taken,omitted,ledger=v.portfolio(q,slots,capital,compound)
    if not taken.empty:
        taken=taken.assign(pnl=taken.notional*taken.net_pct/100,exposure=taken.notional*lev);result['win_pct']=100*(taken.pnl>0).mean()
    else:result['win_pct']=np.nan
    return result,taken,omitted,ledger

def monthly(t,months,slots,lev,capital,compound=True):
    rows=[]
    for m in months:
        for stress in (False,True):
            r,*_=simulate(t[t.month==m],slots,lev,capital,stress,compound);rows.append(dict(month=m,cost='stress' if stress else 'base',**r))
    return pd.DataFrame(rows)

def grid_inputs(e,b,h,fee=4.,slip=1.,stress=10.):
    groups=b[b.event_id.isin(e.event_id)].groupby('event_id');N=len(e);ex=np.empty((N,400),np.int64);r=np.empty((2,400,N))
    for k,x in enumerate(e.itertuples(index=False)):
        p=v.path(groups.get_group(x.event_id).sort_values('close_ms'),int(x.signal_ms),60000,h,'LONG');lo,_,sr,du,*_=v.grid(p,h,'LONG',fee,slip,stress);ex[k]=int(x.signal_ms)+du.ravel()*60000;r[0,:,k]=lo.ravel();r[1,:,k]=sr.ravel()
    return ex,r

def heatmap(e,b,months,h,slots,lev,fee=4.,slip=1.,stress=10.,compound=True):
    """400 cells; portfolio resets per period."""
    ex,r=grid_inputs(e,b,h,fee,slip,stress)
    from engine.live.data.quant_features_lux_horizontal_v34b_matrix import fixed_batch
    from numba import set_num_threads, config
    set_num_threads(min(2,config.NUMBA_NUM_THREADS))
    out=[];t=e.signal_ms.to_numpy(np.int64);s=pd.factorize(e.symbol)[0].astype(np.int64)
    for m in months:
        ix=np.flatnonzero(e.month.to_numpy()==m);out.append(fixed_batch(t[ix],s[ix],np.ascontiguousarray(ex[ix]),np.ascontiguousarray(r[:,:,ix]),slots,lev,compound))
    return np.stack(out)

def full_matrix(root,out,months,rules,horizons,threads=2):
    """Immutable full matrix on selected periods, 4bps fee / 1bps slip / +10bps stress."""
    from engine.live.data.quant_features_lux_horizontal_v34b_matrix import full_batch
    from numba import set_num_threads, config
    set_num_threads(max(1,min(threads,config.NUMBA_NUM_THREADS)))
    root,out=Path(root),Path(out);require(not out.exists(),'Destino matriz existente; no sobrescribir')
    require(len(set(months))==len(months) and len(set(rules))==len(rules) and len(set(horizons))==len(horizons),'Selecciones duplicadas')
    m,e,b,_,_=load(root);out.mkdir(parents=True);meta=dict(version=VERSION,kind='MATRIX',phase='PARTIAL',parent_sha256=sha(root/'summary.json'),months=list(months),rules=list(rules),horizons=list(horizons),fee_bps=4,slip_bps=1,stress_extra_bps=10,compound=True,axes=['month','cost','horizon','grid_tp_major','slots_minus_1','leverage_minus_1','metric'],metrics=['return_pct','book_drawdown_pct','profit_factor','executed'],hashes={},counts={})
    (out/'summary.json').write_text(json.dumps(meta,indent=2))
    for rule in rules:
        q=select(e,months,[rule]);t=q.signal_ms.to_numpy(np.int64);s=pd.factorize(q.symbol)[0].astype(np.int64);arr=np.empty((len(months),2,len(horizons),400,10,10,4),np.float64)
        for hi,h in enumerate(horizons):
            ex,r=grid_inputs(q,b,h)
            for mi,month in enumerate(months):
                ix=np.flatnonzero(q.month.to_numpy()==month);arr[mi,:,hi]=full_batch(t[ix],s[ix],np.ascontiguousarray(ex[ix]),np.ascontiguousarray(r[:,:,ix]))
            print('V34B MATRIX',rule,h,flush=True)
        n=rule+'.npz';np.savez_compressed(out/n,metrics=arr);meta['hashes'][n]=sha(out/n)
        valid=np.isfinite(arr[...,0]).all(axis=(0,1))&(arr[...,3]>0).all(axis=(0,1));positive=valid&(arr[:,0,...,0]>0).all(axis=0);both=valid&(arr[...,0]>0).all(axis=(0,1));meta['counts'][rule]={'base':int(positive.sum()),'both':int(both.sum())};(out/'summary.json').write_text(json.dumps(meta,indent=2))
    meta['phase']='COMPLETE';meta['simulations']=len(months)*2*len(rules)*len(horizons)*400*100;(out/'summary.json').write_text(json.dumps(meta,indent=2));return meta

def import_ranking(root,source,out):
    """Reuse the already computed 91d positive-only reference, not a new optimization."""
    root,out=Path(root),Path(out);require(not out.exists(),'Destino ranking existente');m=json.loads((root/'summary.json').read_text())
    with zipfile.ZipFile(source) as z:
        require(z.testzip() is None,'ZIP resultados corrupto');old=json.loads(z.read('manifest.json'));a=old['input_audit'];require(old['month']==list(MONTHS[:3]) and old['rule']==list(ADV) and old['horizons_min']==list(HORIZONS),'Matriz histórica incompatible')
        require(a['input_sha256']==m['audits'][0]['execution_sha256'] and a['detail_sha256']==m['audits'][0]['detail_sha256'] and a['source_sha256']==sha(Path(v.__file__)),'Origen ranking no coincide con dataset y motor')
        require((old['fee_bps_per_side'],old['slip_bps_per_side'],old['stress_slip_bps_per_side'],old['population'],old['cooldown_min'])==(4,1,11,'UNSEEN_SYMBOLS',120),'Política económica distinta')
        d=read(z,'positive_all_base_and_stress.csv');keys=['rule','horizon_min','tp_pct','sl_pct','slots','leverage'];require(not d.duplicated(keys).any() and set(d.rule)<=set(ADV) and d.horizon_min.isin(HORIZONS).all() and d.tp_pct.isin(v.GRID).all() and d.sl_pct.isin(v.GRID).all() and d.slots.isin(range(1,11)).all() and d.leverage.isin(range(1,11)).all(),'Ranking histórico inválido')
        cols=[f'{month}_{cost}_return_pct' for month in MONTHS[:3] for cost in ('base','stress')];require(np.isfinite(d[cols]).all().all() and (d[cols]>0).all().all(),'Ranking histórico contiene filas no positivas')
        require([int((d.rule==r).sum()) for r in ADV]==old['positive_both_counts'],'Conteos ranking histórico distintos')
        stress_cols=[f'{month}_stress_return_pct' for month in MONTHS[:3]];dd_cols=[f'{month}_{cost}_book_dd_pct' for month in MONTHS[:3] for cost in ('base','stress')];require(np.allclose(d.worst_stress_pct,d[stress_cols].min(axis=1)) and np.allclose(d.worst_book_dd_both_pct,d[dd_cols].min(axis=1)),'Métricas ranking histórico distintas')
        out.mkdir(parents=True);n='positive.csv.gz';d.to_csv(out/n,index=False,compression='gzip');meta=dict(version=VERSION,kind='REFERENCE_RANKING',phase='COMPLETE',parent_sha256=sha(root/'summary.json'),months=old['month'],rules=old['rule'],horizons=old['horizons_min'],simulations=old['simulations'],source_sha256=sha(source),hashes={n:sha(out/n)},counts={r:dict(base=old['positive_base_counts'][i],both=old['positive_both_counts'][i]) for i,r in enumerate(ADV)})
        (out/'summary.json').write_text(json.dumps(meta,indent=2));return meta

def matrix_catalog(root):
    root=Path(root);parent=sha(root/'summary.json');out=[]
    for p in sorted(root.parent.glob(root.name+'_matrix*')):
        try:
            m=json.loads((p/'summary.json').read_text())
            if m['version']==VERSION and m['kind'] in ('MATRIX','REFERENCE_RANKING') and m['phase']=='COMPLETE' and m['parent_sha256']==parent:out.append((p,m))
        except (OSError,ValueError,KeyError):continue
    return out

def ranking(p,m,rule,maxlev=10,maxdd=100.,positive_only=True):
    if m['kind']=='REFERENCE_RANKING':
        require(positive_only,'El ranking importado solo conserva configuraciones positivas en ambos costes')
        n='positive.csv.gz';require(sha(Path(p)/n)==m['hashes'][n],'Hash del ranking histórico incorrecto');d=pd.read_csv(Path(p)/n);d=d[(d.rule==rule)&(d.leverage<=maxlev)&(d.worst_book_dd_both_pct>=-maxdd)].copy();d['positive_all']=True;d=d.rename(columns={'worst_book_dd_both_pct':'worst_book_dd_pct',**{f'{mo}_{c}_return_pct':f'{mo}_{"normal" if c=="base" else "stress"}_pct' for mo in m['months'] for c in ('base','stress')}});return d.sort_values('worst_stress_pct',ascending=False)
    n=rule+'.npz';require(sha(Path(p)/n)==m['hashes'][n],'Hash de matriz incorrecto')
    with np.load(Path(p)/n,allow_pickle=False) as z:a=z['metrics']
    require(a.shape==(len(m['months']),2,len(m['horizons']),400,10,10,4),'Ejes matriz inválidos')
    re=a[...,0];dd=a[...,1];n=a[...,3];valid=np.isfinite(re).all(axis=(0,1))&(n>0).all(axis=(0,1));both=(re>0).all(axis=(0,1));worst=re[:,1].min(axis=0);worstdd=dd.min(axis=(0,1));valid &= worstdd>=-maxdd;valid[:,:,:,maxlev:]=False
    if positive_only:valid &= both
    hi,ci,si,li=np.where(valid);idx=(hi,ci,si,li);d=pd.DataFrame(dict(horizon_min=np.asarray(m['horizons'])[hi],tp_pct=v.GRID[ci//20],sl_pct=v.GRID[ci%20],slots=si+1,leverage=li+1,worst_stress_pct=worst[idx],worst_book_dd_pct=worstdd[idx],positive_all=both[idx]))
    for mi,month in enumerate(m['months']):
        d[month+'_normal_pct']=re[mi,0][idx];d[month+'_stress_pct']=re[mi,1][idx]
    return d.sort_values('worst_stress_pct',ascending=False)

def main():
    a=argparse.ArgumentParser();sp=a.add_subparsers(dest='cmd',required=True);p=sp.add_parser('prepare');p.add_argument('--out',default=str(ROOT));p.add_argument('--inputs',nargs=4,default=DEFAULTS)
    p=sp.add_parser('matrix');p.add_argument('--data',default=str(ROOT));p.add_argument('--out',default=str(ROOT)+'_matrix_91d');p.add_argument('--months',nargs='+',choices=MONTHS,default=list(MONTHS[:3]));p.add_argument('--rules',nargs='+',choices=ADV,default=list(ADV));p.add_argument('--horizons',nargs='+',type=int,choices=HORIZONS,default=list(HORIZONS));p.add_argument('--threads',type=int,default=2)
    p=sp.add_parser('import-ranking');p.add_argument('--data',default=str(ROOT));p.add_argument('--source',default='/tmp/UQ_LUX_91D_1M_7_RULES_RESULTADOS.zip');p.add_argument('--out',default=str(ROOT)+'_matrix_reference');args=a.parse_args()
    if args.cmd=='prepare':
        m=prepare(args.out,args.inputs);print('V34B COMPLETE',m['events'],sum(x['groups'] for x in m['audits']),args.out)
    elif args.cmd=='import-ranking':
        m=import_ranking(args.data,args.source,args.out);print('V34B REFERENCE RANKING COMPLETE',sum(x['both'] for x in m['counts'].values()))
    else:
        m=full_matrix(args.data,args.out,args.months,args.rules,args.horizons,args.threads);print('V34B MATRIX COMPLETE',m['simulations'],m['counts'])
if __name__=='__main__':main()
