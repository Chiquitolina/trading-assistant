"""Standalone V1.5.1 inspector; dual reconciliation and continuity audit."""
import argparse,json,sys,hashlib
from pathlib import Path
import numpy as np
import pandas as pd
import streamlit as st
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from engine.live.data.quant_features_v1 import METHODS,VARIANTS,select_pairs
from engine.live.data.quant_features_geometry_v12 import GEOMETRY_FIELDS,enrich,apply_ranges,visible_fields
from engine.live.data.quant_features_geometry_audit_v12 import sha
from dashboard.views.quant_features_multirun_view import load_bars
from dashboard.views.quant_features_v1_chart import chart as original_chart
from dashboard.views.quant_features_volume_v13_chart import chart,overlay_footprint
from dashboard.views.quant_features_footprint_v131_chart import detail_chart,focus_window
from engine.live.data import quant_features_volume_v13 as vol
from engine.live.data import quant_features_orderflow_v14 as of
from dashboard.views.quant_features_orderflow_v15_chart import chart as flow_chart
from engine.live.data import quant_features_orderflow_v15 as dyn
from engine.live.data import quant_features_orderflow_v151 as integrity

@st.cache_data(max_entries=3,show_spinner='Reconstruyendo ventana PRE/POST desde aggTrades locales...')
def read_live_window(dataset,symbol,expected,root,tf,first,last,signature):
    return integrity.load_window(dataset,symbol,expected,root,tf,first,last)


def comparison_panel(tt,tf,strict,direct,audit,key):
    """Compare identical visible timestamps, not entire cached day."""
    a=dyn.align(tt,strict,tf);b=dyn.align(tt,direct,tf)
    q=audit[audit.close_ms.isin(tt)].copy()
    q.insert(0,'utc',pd.to_datetime(q.close_ms,unit='ms',utc=True))
    recovered=b.valid&~a.valid;lost=a.valid&~b.valid
    c=st.columns(4);c[0].metric('V1.5 estricta',f'{int(a.valid.sum())}/{len(tt)}');c[1].metric('V1.5.1 directa',f'{int(b.valid.sum())}/{len(tt)}');c[2].metric('Velas recuperadas',int(recovered.sum()));c[3].metric('Segmentos estricto → directo',f'{a.segment.nunique()} → {b.segment.nunique()}')
    if lost.any():st.warning(f'{int(lost.sum())} velas válidas estrictas no superan comprobación directa; revisar auditoría.')
    st.caption('Directa: archivo SHA verificado, OHLC propio del TF, tolerancia de volumen base/cotizado 1%; referencia TF agregada de OHLCV 1m original. No se reasignan timestamps. Los minutos vacíos verificados conservan delta 0 y porcentaje/POC indefinidos. No equivale a garantía de cobertura absoluta de trades.')
    with st.expander('Auditoría comparativa · por vela TF',expanded=bool(recovered.any() or lost.any())):
        st.write(q.quality.value_counts().to_dict())
        st.dataframe(q,use_container_width=True)
        st.download_button('Exportar comparación y calidad por vela TF',q.to_csv(index=False).encode(),'orderflow_v151_quality_tf.csv',key='quality_'+key)
    return q


def choose_mode(key):
    return st.radio('Reconciliación CVD',['V1.5.1 directa','V1.5 estricta'],horizontal=True,key='recon_'+key)


@st.cache_data(max_entries=3,show_spinner=False)
def read_flow(path,expected,tf):
    if sha(path)!=expected:raise ValueError('Order flow bar hash mismatch')
    with np.load(path,allow_pickle=False) as z:
        return pd.DataFrame(z[str(tf)],columns=of.COLUMNS).astype({'close_ms':'int64','valid':'bool'})

def flow_manifest(path,run):
    if not path:return None,None
    p=Path(path)
    if (p/'RUNNING').exists() or not (p/'summary.json').exists():return None,None
    m=json.loads((p/'summary.json').read_text())
    if m.get('version')!=of.VERSION or m.get('phase')!='COMPLETE' or not any(x['name']==run.name and x['summary_sha256']==sha(run/'summary.json') for x in m['parents']):raise ValueError('Order Flow no corresponde a esta corrida')
    return p,m

def flow_matrix(path,run,s):
    p,m=flow_manifest(path,run)
    if m is None:st.info('Generá una corrida V1.4 completa, incluso si es un piloto parcial explícito.');return
    st.caption(f"Matriz congelada V1.4 estricta (NO recalculada en V1.5.1) · Ventana UTC {m['start']} – {m['end']} · archivos presentes {m['available_archives']}/{m['planned_archives']} · sólo investigación exploratoria. Comparar con coverage OK, no con ALL.")
    f=read_csv(str(p/'orderflow_matrix.csv'),m['file_hashes']['orderflow_matrix.csv'])
    if f.empty:return
    f=f[f.run.eq(run.name)]
    if f.empty:return
    for k in ['tf','direction','stage','profile','horizon_min','dimension']:
        options=sorted(f[k].unique());v=st.selectbox(k,options,key='of_matrix_'+k);f=f[f[k].eq(v)]
    if st.checkbox('Muestra mínima en ambos períodos',False):f=f[f.dev_sample_ok & f.check_sample_ok]
    st.dataframe(f,use_container_width=True)
    if len(f):st.bar_chart(f.set_index('bucket')[['dev_mean_pct','check_mean_pct']])
    st.download_button('Exportar matriz Order Flow',f.to_csv(index=False).encode(),'orderflow_matrix_filtered.csv')
    with st.expander('Cobertura por vela y activo'):
        st.dataframe(read_csv(str(p/'bar_coverage.csv'),m['file_hashes']['bar_coverage.csv']),use_container_width=True)

from engine.live.data.quant_features_footprint_v13 import footprint,paths,daystr,DAY

@st.cache_data(max_entries=6,show_spinner=False)
def read_csv(path,expected=None):
    if expected and sha(path)!=expected:raise ValueError('Hash mismatch '+path)
    try:return pd.read_csv(path)
    except pd.errors.EmptyDataError:return pd.DataFrame()

LABELS={'pullback_impulse_pct':'Retroceso del primer impulso (%)','pullback_price_pct':'Retroceso desde H1/L1 (%)','pullback_atr':'Retroceso (ATR)','height_atr':'Extensión (ATR)','extension_pct':'Extensión H1/H2 (%)','speed_ratio':'Velocidad 2 / velocidad 1','first_impulse_atr':'Primer impulso (ATR)','second_impulse_atr':'Segundo impulso (ATR)','gap_bars':'Separación (velas)','delta_rsi':'Diferencia RSI','volume_slot_rel':'Volumen relativo a franja'}

def geometry_matrix(path,run,s):
    if not path:st.info('Generá la matriz V1.2 con el comando del README y pasá --geometry-run.');return
    p=Path(path);m=json.loads((p/'summary.json').read_text())
    if m.get('phase')!='COMPLETE' or not any(x['name']==run.name and x['summary_sha256']==sha(run/'summary.json') for x in m['parents']):st.error('La matriz no corresponde a la corrida elegida');return
    f=read_csv(str(p/'geometry_matrix.csv'),m['file_hashes']['geometry_matrix.csv']);f=f[f.run.eq(run.name)]
    if f.empty:st.info('Sin resultados');return
    c=st.columns(3);tf=c[0].selectbox('TF',s['tfs']);side=c[1].selectbox('Dirección',['LONG','SHORT']);stage=c[2].selectbox('Etapa',sorted(f.stage.unique()));c=st.columns(3);profile=c[0].selectbox('Perfil',sorted(f.profile.unique()));dimension=c[1].selectbox('Dimensión',['pullback_impulse_pct','pullback_price_pct','pullback_atr','speed_ratio','filter','factorial','baseline']);h=c[2].selectbox('POST (min)',s['horizons']);g=f[(f.tf==tf)&(f.direction==side)&(f.stage==stage)&(f.profile==profile)&(f.horizon_min==h)&(f.dimension==dimension)]
    st.caption('Cohorte fija: primera formación por H1 y luego H2 único; sin volver a seleccionar por geometría. Muestra sugerida ≥50 casos y ≥10 activos por período. Resultados brutos exploratorios; no fills.')
    if st.checkbox('Sólo muestra mínima en ambos períodos',False):g=g[g.dev_sample_ok & g.check_sample_ok]
    st.dataframe(g,use_container_width=True);st.download_button('Exportar estadística filtrada',g.to_csv(index=False).encode('utf-8'),'geometry_matrix_filtered.csv','text/csv')
    if len(g):st.bar_chart(g.set_index('bucket')[['dev_mean_pct','check_mean_pct']])


def volume_manifest(path,run):
    p=Path(path);m=json.loads((p/'summary.json').read_text())
    if (p/'RUNNING').exists() or m.get('version')!=vol.VERSION or m.get('phase')!='COMPLETE' or not any(x['name']==run.name and x['summary_sha256']==sha(run/'summary.json') for x in m['parents']):raise ValueError('Volumen V1.3 no corresponde a esta corrida completa')
    return p,m


def volume_matrix(path,run,s):
    p,m=volume_manifest(path,run);f=read_csv(str(p/'volume_matrix.csv'),m['file_hashes']['volume_matrix.csv']);f=f[f.run.eq(run.name)]
    st.caption('Cohortes fijas V1.2. Referencia: 20 velas previas a Base. LOW <0.75, HIGH ≥1.5; SHALLOW <20%, DEEP ≥50%. UNKNOWN no se convierte en volumen bajo. POST dentro de cada período. Exploratorio, sin fills.')
    c=st.columns(3);tf=c[0].selectbox('TF',s['tfs']);side=c[1].selectbox('Dirección',['LONG','SHORT']);stage=c[2].selectbox('Etapa',sorted(f.stage.unique()));c=st.columns(3);profile=c[0].selectbox('Perfil',sorted(f.profile.unique()));dimension=c[1].selectbox('Dimensión',sorted(f.dimension.unique()));h=c[2].selectbox('POST (min)',s['horizons']);g=f[(f.tf==tf)&(f.direction==side)&(f.stage==stage)&(f.profile==profile)&(f.horizon_min==h)&(f.dimension==dimension)]
    if st.checkbox('Sólo muestra mínima en ambos períodos',False):g=g[g.dev_sample_ok & g.check_sample_ok]
    st.dataframe(g,use_container_width=True)
    if len(g):st.bar_chart(g.set_index('bucket')[['dev_mean_pct','check_mean_pct']])
    st.download_button('Exportar estadística volumen',g.to_csv(index=False).encode(),'volume_matrix_filtered.csv','text/csv')
    with st.expander('Cobertura de reconstrucción'):st.dataframe(read_csv(str(p/'coverage.csv'),m['file_hashes']['coverage.csv']),use_container_width=True)


@st.cache_data(max_entries=2,show_spinner='Leyendo aggTrades verificados...')
def load_footprint(root,symbol,b,t,tf,levels,signature):
    return footprint(root,symbol,b,t,tf,levels)


def footprint_panel(fig,b,t,row,show,pre,post,root,context):
    if not root or not st.checkbox('Footprint real · detalle de compras/ventas ejecutadas',False,key='fp_'+context):
        st.plotly_chart(fig,use_container_width=True);return
    st.caption('Footprint V1.3.1: validación independiente del CVD seleccionado (quote y rango de precio); puede mostrar cobertura diferente, incluso en velas sin trades. No es libro L2. Rojo: ventas agresoras; verde: compras agresoras. Niveles agrupados por rango de cada vela, no ticks individuales. Hora UTC.')
    focus=st.selectbox('Centrar footprint en',['Valle/Rebote','H1/L1','H2/L2','Base'],key='fp_focus_'+context)
    key={'Valle/Rebote':'valley_ms','H1/L1':'anchor_ms','H2/L2':'h2_ms','Base':'base_ms'}[focus]
    c=st.columns(2);n=c[0].slider('Velas footprint',1,30,8,key='fp_n_'+context);levels=c[1].slider('Niveles por vela',2,24,12,key='fp_levels_'+context)
    scale=st.radio('Escala horizontal',['Común a la ventana','Por vela (sólo comparación interna)'],horizontal=True,key='fp_scale_'+context)
    labels=st.checkbox('Mostrar cantidades (hasta 8 velas y 12 niveles)',True,key='fp_labels_'+context)
    overlay=st.checkbox('Superponer también en gráfico general',False,key='fp_overlay_'+context)
    if show:
        mode=st.radio('Ventana de Footprint',['Centrada en ancla','Recorrer POST completo'],horizontal=True,key='fp_mode_'+context)
    else:mode='Centrada en ancla'
    if mode=='Recorrer POST completo':
        wlo,whi=dyn.window(t,row,show,pre,post);i=int(np.searchsorted(t,int(row.close_ms)))+1
        if i>=whi:st.plotly_chart(fig,use_container_width=True);st.info('No hay velas POST en el dataset');return
        total=whi-i;pages=(total+n-1)//n
        page=st.selectbox('Bloque POST (sin solapamiento)',list(range(1,pages+1)),format_func=lambda p:f'{p}/{pages} · velas {(p-1)*n+1}–{min(p*n,total)} de {total}',key='fp_page_'+context)
        lo=i+(page-1)*n;hi=min(whi,lo+n)
    else:lo,hi=focus_window(t,row,show,pre,post,key,n)
    sub=t[lo:hi];start=int(sub[0])-int(row.tf)*60000;end=int(sub[-1]);days=[daystr(d) for d in range(start//DAY*DAY,(end-1)//DAY*DAY+DAY,DAY)];signature=[]
    for day in days:
        for p in paths(root,row.symbol,day):
            signature.append((str(p),p.stat().st_mtime_ns,p.stat().st_size) if p.exists() else (str(p),0,0))
    general_drawn=False
    try:
        f,cov,meta=load_footprint(str(root),str(row.symbol),b[lo:hi],sub,int(row.tf),levels,tuple(signature))
        if overlay:overlay_footprint(fig,f,int(row.tf))
        st.plotly_chart(fig,use_container_width=True)
        general_drawn=True
        st.subheader('Footprint ampliado · '+str(row.symbol))
        st.caption(f"Velas reconciliadas: {int(cov.status.eq('RECONCILED_1PCT').sum())}/{len(cov)} · tolerancia quote 1% · archivos ausentes: {meta['missing_days']}")
        if meta['missing_days']:
            st.code('nice -n 15 ionice -c2 -n7 python3 -m engine.live.data.quant_features_footprint_v13 --root '+__import__('shlex').quote(str(root))+' --symbol '+__import__('shlex').quote(str(row.symbol))+' --start '+days[0]+' --end '+days[-1]+' --max-mib 1024',language='bash')
        if not f.empty:
            detail=detail_chart(b[lo:hi],sub,row,f,cov,levels,'global' if scale.startswith('Común') else 'candle',labels,show)
            st.plotly_chart(detail,use_container_width=True,config={'scrollZoom':True,'displaylogo':False})
            st.caption('Escala común: anchura comparable entre velas. Escala por vela: sólo proporciones dentro de cada vela. La línea amarilla separa el cierre de detección de lo posterior. Gris: sin reconciliación.')
        else:st.warning('Sin datos reconciliados: no se dibuja footprint.')
        with st.expander('Cobertura footprint y delta por vela',expanded=True):
            display=cov.copy();display.insert(0,'UTC',pd.to_datetime(display.close_ms,unit='ms',utc=True));st.dataframe(display,use_container_width=True)
            st.download_button('Exportar footprint por nivel',f.to_csv(index=False).encode(),'footprint_levels.csv','text/csv',key='fp_export_'+context)
            st.download_button('Exportar delta y cobertura',cov.to_csv(index=False).encode(),'footprint_delta.csv','text/csv',key='fp_delta_'+context)
    except Exception as exc:
        st.warning('Footprint no disponible: '+str(exc))
        if not general_drawn:st.plotly_chart(fig,use_container_width=True)


def independent_explorer(s,root):
    """No RSI event filter; scan explicit local date range for a single symbol/TF."""
    import datetime as dt
    if not root:st.info('Pasá --footprint-root');return
    st.caption('Escaneo independiente de eventos RSI. Sólo operaciones locales; máximo 7 días por consulta. No es un backtest.')
    c=st.columns(2);symbol=c[0].selectbox('Activo CVD',s['symbols'],key='ind_symbol');tf=c[1].selectbox('TF CVD',s['tfs'],key='ind_tf')
    ds=json.loads((Path(s['dataset'])/'plan.json').read_text());a=pd.to_datetime(ds['origin_ms'],unit='ms',utc=True).date();z=pd.to_datetime(ds['end_ms']-1,unit='ms',utc=True).date()
    c=st.columns(2);start=c[0].date_input('Desde UTC',max(a,z-dt.timedelta(days=1)),min_value=a,max_value=z,key='ind_start');end=c[1].date_input('Hasta UTC inclusive',z,min_value=a,max_value=z,key='ind_end')
    if not 0<=(end-start).days<=6:st.warning('Seleccioná entre 1 y 7 días');return
    if not st.checkbox('Ejecutar exploración local',False,key='ind_run'):return
    try:
        b,t=load_bars(s['dataset'],symbol,tf,s['source_hashes'][symbol]);lo=int(pd.Timestamp(start,tz='UTC').timestamp()*1000);hi=int(pd.Timestamp(end+dt.timedelta(days=1),tz='UTC').timestamp()*1000);mask=(t>lo)&(t<=hi)&(t-tf*60000>=lo);tt=t[mask];bb=b[mask]
        if not len(tt):st.info('Sin velas');return
        days=dyn.requested_days(tt[0],tt[-1],tf);sig=dyn.signature(root,symbol,days);strict,direct,diag,quality,archives=read_live_window(s['dataset'],symbol,s['source_hashes'][symbol],root,tf,int(tt[0]),int(tt[-1]),sig);mode=choose_mode('ind');f=direct if mode=='V1.5.1 directa' else strict;comparison_panel(tt,tf,strict,direct,quality,'ind');x=dyn.align(tt,f,tf);ev=dyn.scan(bb,tt,x);ev['reconciliation_mode']=mode
        st.caption(f"Cobertura {int(x.valid.sum())}/{len(x)} · Segmentos {x.segment.nunique()} · Días ausentes {[d for d,h in archives.items() if h is None]}")
        names=sorted(ev.detector.unique());default=[k for k in names if k in ('PRICE_CVD_DIVERGENCE','TRIPLE_DIVERGENCE')];chosen=st.multiselect('Detectores',names,default=default,key='ind_detectors');filtered=ev[ev.detector.isin(chosen)].copy();st.dataframe(filtered,use_container_width=True)
        st.download_button('Exportar catálogo independiente',ev.to_csv(index=False).encode(),'cvd_independent_catalog.csv')
        if len(filtered):
            i=st.number_input('Evento independiente',1,len(filtered),1,key='ind_case');r=filtered.iloc[int(i)-1];j=int(np.searchsorted(tt,int(r.known_ms)));l=max(0,j-80);h=min(len(tt),j+1+(30 if st.checkbox('Mostrar 30 velas POST',False,key='ind_post') else 0));times=pd.to_datetime(tt[l:h],unit='ms',utc=True)
            from plotly.subplots import make_subplots
            import plotly.graph_objects as go
            v=x.iloc[l:h];fig=make_subplots(rows=4,cols=1,shared_xaxes=True,row_heights=[.45,.15,.25,.15]);w=bb[l:h];fig.add_trace(go.Candlestick(x=times,open=w[:,0],high=w[:,1],low=w[:,2],close=w[:,3],name='Precio'),row=1,col=1);fig.add_trace(go.Scatter(x=times,y=w[:,6],name='RSI6'),row=2,col=1);fig.add_trace(go.Candlestick(x=times,open=v.open,high=v.high,low=v.low,close=v.close,name='CVD USDT'),row=3,col=1);fig.add_trace(go.Bar(x=times,y=v.delta_pct,name='Delta %'),row=4,col=1);fig.add_vline(x=pd.to_datetime(int(r.known_ms),unit='ms',utc=True).to_pydatetime(),line_dash='dash',line_color='orange');fig.update_xaxes(rangeslider_visible=False);fig.update_layout(height=900);st.plotly_chart(fig,use_container_width=True)
        with st.expander('Diagnóstico de cobertura'):
            st.dataframe(diag,use_container_width=True)
            st.download_button('Exportar diagnóstico de minutos',diag.to_csv(index=False).encode(),'orderflow_v151_gaps_1m.csv',key='ind_gap')
    except Exception as exc:st.error(str(exc))

def main():
    p=argparse.ArgumentParser();p.add_argument('--run',required=True,nargs='+');p.add_argument('--geometry-run');p.add_argument('--volume-run',required=True);p.add_argument('--footprint-root');p.add_argument('--orderflow-run');a=p.parse_args();runs=[str(Path(x).resolve()) for x in a.run]
    st.set_page_config(page_title='Universal Quant Features V1.5.1',layout='wide');st.title('Universal Quant Features V1.5.1 — Order Flow Integrity & Continuity');st.caption('Offline · V1 y HTF intactos · Sin operaciones')
    run=Path(st.selectbox('Corrida / dataset',runs,format_func=lambda x:Path(x).name));sp=run/'summary.json'
    if (run/'RUNNING').exists() or not sp.exists():st.error('Corrida no completada');return
    s=json.loads(sp.read_text());st.caption('Dataset '+s['dataset_sha256'][:16]+' · UTC · '+str(s['tfs'])+' minutos')
    mode=st.radio('Vista',['Inspector','Explorador CVD independiente','Matriz original','Geometría estadística','Volumen estadístico','Order Flow estadístico','Referencias originales'],horizontal=True,key='mode_'+str(run))
    if mode=='Explorador CVD independiente':independent_explorer(s,a.footprint_root);return
    if mode=='Order Flow estadístico':flow_matrix(a.orderflow_run,run,s);return
    if mode=='Volumen estadístico':volume_matrix(a.volume_run,run,s);return
    if mode=='Geometría estadística':geometry_matrix(a.geometry_run,run,s);return
    if mode=='Referencias originales':st.dataframe(read_csv(str(run/'legacy_full.csv')),use_container_width=True);return
    if mode=='Matriz original':
        f=read_csv(str(run/'matrix.csv'));c=st.columns(5);kind=c[0].selectbox('Familia',sorted(f.kind.unique()));side=c[1].selectbox('Dirección',['SHORT','LONG']);tf=c[2].selectbox('TF',s['tfs']);h=c[3].selectbox('POST (min)',s['horizons']);metric=c[4].selectbox('Ranking',['dev_return_mean','dev_mfe_med','dev_balanced_05_pct','dev_mfe_atr_med','dev_balanced_1atr_pct']);f=f[(f.kind==kind)&(f.direction==side)&(f.tf==tf)&(f.horizon_min==h)]
        if st.checkbox('Sólo muestra mínima desarrollo',True):f=f[f.dev_rank_eligible]
        st.dataframe(f.sort_values(metric,ascending=False),use_container_width=True);return
    c=st.columns(4);kind=c[0].selectbox('Familia',['events','impulses','references']);symbol=c[1].selectbox('Activo',s['symbols'],index=s['symbols'].index('BTCUSDT') if 'BTCUSDT' in s['symbols'] else 0);side=c[2].selectbox('Dirección',['SHORT','LONG']);tf=c[3].selectbox('TF',s['tfs'],format_func=lambda x:'1h (60m)' if x==60 else str(x)+'m');rel=f'{kind}/{symbol}.csv.gz';e=read_csv(str(run/rel),s['file_hashes'].get(rel));e=e[(e.direction==side)&(e.tf==tf)].copy() if len(e) else e
    if e.empty:st.info('No hay eventos');return
    if kind!='references':
        c=st.columns(3);method=c[0].selectbox('Método',list(METHODS));threshold=c[1].selectbox('Umbral',METHODS[method][1]);variant=c[2].selectbox('Variante',VARIANTS if kind=='events' else ['BASE']);e=select_pairs(e,method,threshold,variant) if kind=='events' else e[(e.method==method)&(e.threshold==threshold)]
    else:
        profile=st.selectbox('Perfil',sorted(e.profile.unique()));e=e[e.profile==profile]
    if e.empty:st.info('Sin coincidencias');return
    stage=st.selectbox('Etapa',sorted(e.stage.unique()));e=e[e.stage==stage].sort_values('close_ms').copy();before=len(e)
    context=hashlib.sha256(str((str(run),kind,symbol,side,tf,stage,method if kind!='references' else profile,threshold if kind!='references' else None,variant if kind!='references' else None)).encode()).hexdigest()[:16]
    ofp,ofm=flow_manifest(a.orderflow_run,run);ofrel=f'features/{run.name}/{symbol}.csv.gz';has_flow=ofm is not None and ofrel in ofm['file_hashes']
    if kind=='events':
        e=enrich(e);vp,vm=volume_manifest(a.volume_run,run);vrel=f'features/{run.name}/{symbol}.csv.gz';e=vol.join_features(e,read_csv(str(vp/vrel),vm['file_hashes'][vrel]));st.caption('Filtros sobre la selección original V1, sin promover otra divergencia del mismo H1. Los retrocesos >100% se conservan.')
        with st.expander('Filtros de retroceso y geometría',expanded=True):
            keys=st.multiselect('Activar filtros',list(GEOMETRY_FIELDS),format_func=lambda x:LABELS[x],key='filters_'+context);ranges={}
            for key in keys:
                values=e[key].replace([np.inf,-np.inf],np.nan).dropna()
                if values.empty:st.warning(LABELS[key]+': sin valores');return
                lo=float(values.min());hi=float(values.max());c=st.columns(2);low=c[0].number_input(LABELS[key]+' · mín',value=lo,format='%.8f',key=context+key+'lo');high=c[1].number_input(LABELS[key]+' · máx',value=hi,format='%.8f',key=context+key+'hi');ranges[key]=(low,high)
            try:e=apply_ranges(e,ranges)
            except ValueError as exc:st.warning(str(exc));return
        with st.expander('Filtros de volumen por tramo',expanded=True):
            st.caption('Volumen cotizado, referencia fija de 20 velas anteriores a la base. Filtros sobre población original, no se promueve otro H2.')
            st.write(e[vol.STATUS].value_counts().to_dict())
            keys=st.multiselect('Activar filtros de volumen',list(vol.FILTER_FIELDS),key='vol_filters_'+context);ranges={}
            for key in keys:
                values=e[key].replace([np.inf,-np.inf],np.nan).dropna()
                if values.empty:st.warning(key+': sin datos');return
                c=st.columns(2);ranges[key]=(c[0].number_input(key+' · mín',value=float(values.min()),format='%.8f',key='v'+context+key+'lo'),c[1].number_input(key+' · máx',value=float(values.max()),format='%.8f',key='v'+context+key+'hi'))
            try:e=vol.apply_volume_ranges(e,ranges)
            except ValueError as exc:st.warning(str(exc));return
    if kind=='events' and has_flow:
        e=e.merge(read_csv(str(ofp/ofrel),ofm['file_hashes'][ofrel]),on=vol.KEYS,how='left',validate='many_to_one',indicator=True)
        if not e._merge.eq('both').all():st.error('Faltan identidades de Order Flow');return
        e=e.drop(columns='_merge')
        with st.expander('Filtros Order Flow y mecanismos'):
            st.caption('Métricas V1.4 estrictas congeladas (no recalculadas por V1.5.1). FORMATION para etapas posteriores. Mecanismos no exclusivos, proxies PRE, no señales de trading.')
            st.write(e[of.STATUS].value_counts().to_dict())
            if st.checkbox('Sólo estructura completamente reconciliada',False,key='of_ok_'+context):e=e[e[of.STATUS].eq('OK')]
            keys=st.multiselect('Atributos Order Flow',list(of.FIELDS),key='of_filters_'+context)
            for k in keys:
                v=e[k].replace([np.inf,-np.inf],np.nan).dropna()
                if v.empty:st.warning(k+': sin valores');return
                c=st.columns(2);lo=c[0].number_input(k+' mín',value=float(v.min()),key='of'+context+k+'lo',format='%.8f');hi=c[1].number_input(k+' máx',value=float(v.max()),key='of'+context+k+'hi',format='%.8f')
                if lo>hi:st.warning('Rango inválido');return
                e=e[e[k].between(lo,hi)]
    elif kind=='events':st.info('Sin atributos estadísticos V1.4 para este activo; el inspector puede reconstruir la ventana bajo demanda.')
    st.caption(f'{len(e)} / {before} casos en la selección')
    if e.empty:st.info('Sin coincidencias para estos filtros');return
    show=st.checkbox('Mostrar POST y excursiones',False,key='post_'+context);pre=st.slider('Velas PRE (mínimo visible)',30,200,80);post=st.slider('Velas POST del gráfico',1,120,30) if show else 0
    allowed=visible_fields(e,show);default=[x for x in ['close_ms','stage','move_pct','impulse_atr','impulse_percentile','pullback_impulse_pct','pullback_price_pct','pullback_atr','height_atr','delta_rsi','speed_ratio','volume_slot_rel','valley_volume_rel','pullback_volume_mean_rel','impulse2_vs_impulse1_volume','volume_status','flow_status','valley_delta_pct','h2_delta_pct','i2_vs_i1_aligned_delta_change','cvd_extreme_confirm'] if x in allowed]
    if show:default += [x for x in allowed if x.startswith(('mfe_','mae_','return_')) and '_atr_' not in x]
    cols=st.multiselect('Columnas visibles',allowed,default=default,key='cols_'+context+str(show));e=e.reset_index(drop=True);view=e[cols].copy();view.insert(0,'caso',np.arange(1,len(e)+1))
    if 'close_ms' in view:view['close_ms']=pd.to_datetime(view.close_ms,unit='ms',utc=True)
    st.dataframe(view,use_container_width=True);st.download_button('Exportar CSV completo de la selección'+(' con POST' if show else ' (PRE sin POST)'),e[allowed].to_csv(index=False).encode('utf-8'),f'{symbol}_{tf}m_{side}_{stage}_v13.csv','text/csv')
    n=st.number_input('Caso',min_value=1,max_value=len(e),value=1,step=1,key='case_'+context+'_'+str(len(e)));row=e.iloc[int(n)-1]
    if kind=='events':
        c=st.columns(4)
        for col,k in zip(c,['pullback_impulse_pct','pullback_price_pct','pullback_atr','speed_ratio']):col.metric(LABELS[k],f'{row[k]:.3f}' if pd.notna(row[k]) else 'N/D')
        st.dataframe(pd.DataFrame([dict(ancla=label,utc=pd.to_datetime(int(row[ms]),unit='ms',utc=True),precio=row[price]) for label,ms,price in [('Base','base_ms','base_price'),('H1/L1','anchor_ms','h1_price'),('Valle/Rebote','valley_ms','valley_price'),('H2/L2','h2_ms','h2_price')]]),use_container_width=True)
    try:
        b,t=load_bars(s['dataset'],symbol,tf,s['source_hashes'][symbol])
        if kind=='events':
            relative=st.checkbox('Volumen relativo a referencia PRE',True,key='relative_'+context)
            lo,hi=dyn.window(t,row,show,pre,post);tt=t[lo:hi]
            live=st.checkbox('Reconstruir Order Flow para toda la ventana visible (aggTrades locales)',True,key='live_'+context)
            structures=st.checkbox('Pivotes, horizontales y directrices CVD',True,key='structures_'+context)
            mechanisms=st.checkbox('Detectores dinámicos CVD',True,key='mechanisms_'+context)
            fdata=None;diag=pd.DataFrame();archives=None;quality=None;recon_mode='V1.4 congelada'
            if live and a.footprint_root:
                days=dyn.requested_days(tt[0],tt[-1],tf);sig=dyn.signature(a.footprint_root,symbol,days)
                strict,direct,diag,quality,archives=read_live_window(s['dataset'],symbol,s['source_hashes'][symbol],a.footprint_root,tf,int(tt[0]),int(tt[-1]),sig)
                recon_mode=choose_mode(context);fdata=direct if recon_mode=='V1.5.1 directa' else strict
                quality=comparison_panel(tt,tf,strict,direct,quality,context)
                st.caption('Vista local bajo demanda. CVD empieza en el primer tramo reconciliado del día inicial visible; no es el origen absoluto del mercado. No descarga ni modifica archivos.')
                missing=[d for d,h in archives.items() if h is None]
                if missing:st.warning('Archivos locales pendientes: '+', '.join(missing))
            elif has_flow:
                frel=f'bars/{symbol}.npz';fdata=read_flow(str(ofp/frel),ofm['file_hashes'][frel],tf)
                st.caption('Usando la corrida V1.4 congelada, cuya cobertura puede ser menor que la ventana.')
            if fdata is not None:
                fig,audit,viewflow,events,post_table=flow_chart(b,t,row,fdata,show,pre,post,relative,structures,mechanisms)
                if quality is not None:
                    viewflow=viewflow.merge(quality.drop(columns=['utc']),on='close_ms',how='left',validate='one_to_one')
                    viewflow['reconciliation_mode']=recon_mode
                    # Visible markers distinguish recovered TF bars from original strict bars.
                    if recon_mode=='V1.5.1 directa':
                        recovered=viewflow[viewflow.valid & viewflow.strict_valid.eq(False)]
                        if len(recovered):
                            import plotly.graph_objects as go
                            fig.add_trace(go.Scatter(x=pd.to_datetime(recovered.close_ms,unit='ms',utc=True),y=recovered.close,mode='markers',marker=dict(symbol='circle-open',size=11,color='#e6ad55',line=dict(width=2)),name='Recuperada por V1.5.1',text=recovered.quality,hovertemplate='%{x}<br>%{text}<extra></extra>'),row=4,col=1)
                else:viewflow['reconciliation_mode']=recon_mode
                events['reconciliation_mode']=recon_mode
                post_table['reconciliation_mode']=recon_mode
                pp=viewflow.close_ms.gt(int(row.close_ms));good=viewflow.valid
                c=st.columns(3);c[0].metric('PRE reconciliado',f'{int((good&~pp).sum())}/{int((~pp).sum())}');c[1].metric('POST reconciliado',f'{int((good&pp).sum())}/{int(pp.sum())}');c[2].metric('Segmentos CVD visibles',int(viewflow.segment.nunique()))
                st.caption('Gris: vela no reconciliada. Diamante: origen de segmento. No se comparan CVD de segmentos diferentes. Detectores conocidos al cierre de confirmación; no son señales operativas.')
                if not good.all():st.warning('Hay huecos de Order Flow. Precio/RSI y CVD comparten el mismo eje temporal, pero no inventamos volumen faltante.')
                footprint_panel(fig,b,t,row,show,pre,post,a.footprint_root,context)
                with st.expander('Order Flow por vela y por tramo',expanded=True):
                    # Formation metrics use only Base through H2, including in POST mode.
                    attrs=of.pair_flow(fdata,row)
                    st.dataframe(pd.DataFrame([{'métrica':k,'valor':attrs.get(k)} for k in [of.STATUS,*of.FIELDS]]),use_container_width=True)
                    st.dataframe(viewflow,use_container_width=True);st.download_button('Exportar CVD, delta, perfil y segmentos',viewflow.to_csv(index=False).encode(),'orderflow_v151_bars.csv',key='of_export_'+context)
                with st.expander('Diagnóstico de reconciliación 1m',expanded=not good.all()):
                    if archives is None:st.info('Activá reconstrucción local para identificar la causa a nivel de 1m.')
                    else:
                        diag=diag[(diag.close_ms>int(tt[0])-tf*60000)&(diag.close_ms<=int(tt[-1]))].copy()
                        diag.insert(0,'utc',pd.to_datetime(diag.close_ms,unit='ms',utc=True));st.caption('Incluye rechazos del modo antiguo, aunque el TF directo los recupere. Compensación vecina es sólo diagnóstico retrospectivo, no un detector ni una reasignación.')
                        st.dataframe(diag,use_container_width=True)
                        st.download_button('Exportar diagnóstico',diag.to_csv(index=False).encode(),'orderflow_v151_gaps_1m.csv',key='gaps_'+context)
                with st.expander('Detectores CVD y estructuras (ventana visible)',expanded=True):
                    st.caption('Pivotes 2 izquierda + 2 derecha; divergencia precio–CVD usa cierre CVD en pivotes de precio; triple usa RSI6 en esos pivotes. Directrices proyectadas desde confirmación, no retrospectivas. Umbrales exploratorios.')
                    st.dataframe(events,use_container_width=True);st.download_button('Exportar detectores causales',events.to_csv(index=False).encode(),'orderflow_v151_detectors.csv',key='det_'+context)
                if show:
                    with st.expander('POST · Reconfirmaciones y eficiencia dinámica',expanded=True):
                        st.dataframe(post_table,use_container_width=True);st.download_button('Exportar evolución POST',post_table.to_csv(index=False).encode(),'orderflow_v151_post.csv',key='evol_'+context)
                        if not post_table.empty:
                            ef=post_table.set_index(pd.to_datetime(post_table.close_ms,unit='ms',utc=True));st.line_chart(ef[['efficiency_pct_per_10pp']])
            else:
                fig,audit=chart(b,t,row,show,pre,post,relative);footprint_panel(fig,b,t,row,show,pre,post,a.footprint_root,context)
            st.dataframe(pd.DataFrame([{'métrica':k,'valor':row.get(k)} for k in [vol.STATUS,*vol.FIELDS]]),use_container_width=True);st.caption('Auditoría física causal del ancla: no modifica el evento original ni sus métricas. Compara extremos de velas, sin orden intravela.');st.json(audit)
        else:st.plotly_chart(original_chart(b,t,row,show,pre,post),use_container_width=True)
    except Exception as exc:st.error('No se pudo verificar/dibujar el caso: '+str(exc))
    if show:st.dataframe(pd.DataFrame([{'horizon_min':h,'mfe_pct':row.get(f'mfe_{h}'),'mae_pct':row.get(f'mae_{h}'),'return_pct':row.get(f'return_{h}')} for h in s['horizons']]),use_container_width=True)
if __name__=='__main__':main()
