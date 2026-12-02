"""Read-only inspector of Pump Divergence V2; no production reads/writes."""
from pathlib import Path
import json
import hashlib
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data.rsi_market_history_v351 import load_symbol
from engine.live.data.rsi_pump_divergence_v2 import aggregate
from engine.live.data.rsi_pump_divergence_audit_v2 import digest,VERSION,MODE,TRADE_STAGES
ROOT=Path(__file__).resolve().parents[2]
DATASET=ROOT/'reports/rsi_market_v351/nov30_30d'
RUNS=ROOT/'reports/rsi_pump_divergence_v2'

def read_run(path,dataset,load_post=True):
    path,dataset=Path(path),Path(dataset);s=json.loads((path/'summary.json').read_text());p=json.loads((dataset/'plan.json').read_text())
    if s['version']!=VERSION or s['mode']!=MODE or (dataset/'.fetch.lock').exists():raise ValueError('Run incompatible')
    if any(s[k]!=p[k] for k in ('start_ms','end_ms')) or not set(s['symbols'])<=set(p['symbols']):raise ValueError('Plan incompatible')
    hashes={x:json.loads((dataset/(x+'.json')).read_text())['sha256'] for x in s['symbols']}
    if digest(p,hashes)!=s['dataset_sha256']:raise ValueError('Dataset distinto')
    ev=pd.read_csv(path/'signals.csv');
    direction=s.get('direction','SHORT')
    if direction not in ('SHORT','LONG') or (direction=='LONG' and len(ev) and ('direction' not in ev or not ev.direction.eq('LONG').all())):raise ValueError('Dirección incompatible')
    post=pd.read_csv(path/'excursions.csv') if load_post else None;coh=pd.read_csv(path/'cohorts.csv')
    if len(ev)!=s['event_count'] or ev.event_id.duplicated().any():raise ValueError('Identidades/conteos incompatibles')
    if load_post and (len(post)!=s['outcome_count'] or post.duplicated(['event_id','delay_bars','horizon_min']).any() or not set(post.event_id)<=set(ev.event_id)):raise ValueError('Identidades/conteos POST incompatibles')
    return s,p,ev,post,coh

# V2.1: derived PRE geometry, independent of the V2 detector and POST outcomes.
BASIC_GEOMETRY=('height_wick_pct','gap_bars','gap_minutes','pullback_pct','slope_wick_pct_min')
ADVANCED_GEOMETRY=('height_close_pct','slope_close_pct_min','height_wick_tr14','height_close_tr14','first_impulse_pct','second_impulse_pct','impulse_ratio','pre_tr14_pct')

def basic_geometry(events):
    """Existing CSV fields suffice; no historical rescan."""
    result=events.copy()
    if result.empty:
        for k in BASIC_GEOMETRY:result[k]=pd.Series(dtype=float)
        return result
    for k in ('h1_price','h2_price','h1_ms','h2_ms','tf','gap_bars','pullback_pct'):
        result[k]=pd.to_numeric(result[k],errors='raise')
    h1,h2=result.h1_price,result.h2_price
    gap=(result.h2_ms-result.h1_ms)/60000
    if not (np.isfinite(h1)&np.isfinite(h2)&(h1>0)&(h2>0)&(gap>0)&(gap==result.gap_bars*result.tf)).all():
        raise ValueError('Geometría V2 incompatible: precio o separación')
    result['height_wick_pct']=100*(h2/h1-1)*np.where(result['direction'].eq('LONG'),-1,1) if 'direction' in result else 100*(h2/h1-1)
    result['gap_minutes']=gap
    result['slope_wick_pct_min']=result.height_wick_pct/gap
    return result

def apply_geometry_bounds(events,bounds):
    """Inclusive bounds; unknowns survive only when the metric has no active filter."""
    keep=pd.Series(True,index=events.index)
    for name,(lo,hi) in bounds.items():
        if lo is None and hi is None:continue
        if lo is not None and hi is not None and lo>hi:raise ValueError(f'Rango invertido: {name}')
        x=pd.to_numeric(events[name],errors='coerce')
        keep &= np.isfinite(x)
        if lo is not None:keep &= x>=lo
        if hi is not None:keep &= x<=hi
    return events.loc[keep].copy()

def anchor_geometry(bars,ts,e):
    """Only H1/H2 and bars through H2; TR14 uses exactly 14 bars before H1.
    Impulse 1 = frozen V2 base -> H1; impulse 2 = intermediate low -> H2.
    Close-based height uses the original anchor candles, not a new pivot search.
    """
    long=e.get('direction')=='LONG';col=2 if long else 1;opposite=1 if long else 2;sign=-1 if long else 1
    j,k,i=(int(e[x]) for x in ('h1_i','h2_i','signal_i'))
    if not 0<=j<k<=i<len(ts) or k-j<2 or any(int(ts[n])!=int(e[t]) for n,t in ((j,'h1_ms'),(k,'h2_ms'),(i,'close_ms'))):
        raise ValueError('Anclajes incompatibles')
    from engine.live.data.rsi_pump_divergence_v2 import valid_ohlcv
    if not valid_ohlcv(bars[j:k+1]).all() or not np.allclose([bars[j,col],bars[k,col],bars[j,6],bars[k,6]],[e['h1_price'],e['h2_price'],e['h1_rsi'],e['h2_rsi']],rtol=1e-9,atol=1e-9):
        raise ValueError('Evidencia de anclajes no coincide')
    base=float(e['base_price']);base_idx=int(np.searchsorted(ts,int(e['base_ms'])))
    if not 0<=base_idx<j or ts[base_idx]!=int(e['base_ms']) or not np.isfinite(base) or base<=0 or not np.isclose(bars[base_idx,opposite],base,rtol=1e-9,atol=0):
        raise ValueError('Base PRE incompatible')
    p1,p2=bars[j,col],bars[k,col];c1,c2=bars[j,3],bars[k,3]
    valley=float(bars[j+1:k,opposite].max() if long else bars[j+1:k,opposite].min());gap=(ts[k]-ts[j])/60000
    a=sign*100*(p1/base-1);b=sign*100*(p2/valley-1)
    tr=np.nan
    if j>=15 and valid_ohlcv(bars[j-15:j]).all():
        h,l,prev=bars[j-14:j,1],bars[j-14:j,2],bars[j-15:j-1,3]
        tr=float(np.maximum.reduce([h-l,np.abs(h-prev),np.abs(l-prev)]).mean())
    valid_tr=np.isfinite(tr) and tr>0
    return dict(height_close_pct=sign*100*(c2/c1-1),slope_close_pct_min=sign*100*(c2/c1-1)/gap,
                height_wick_tr14=sign*(p2-p1)/tr if valid_tr else np.nan,height_close_tr14=sign*(c2-c1)/tr if valid_tr else np.nan,
                first_impulse_pct=a,second_impulse_pct=b,impulse_ratio=b/a if a>0 else np.nan,pre_tr14_pct=100*tr/p1 if valid_tr else np.nan)

def enrich_geometry(events,dataset,plan):
    """Read each symbol once, reuse aggregation and anchor geometry across stages."""
    if events.empty:return events.assign(**{k:pd.Series(dtype=float) for k in ADVANCED_GEOMETRY})
    rows=[]
    for symbol,group in events.groupby('symbol',sort=False):
        grid,_=load_symbol(Path(dataset),plan,symbol)
        for tf,part in group.groupby('tf',sort=False):
            bars,ts=aggregate(grid,plan['origin_ms'],int(tf));cache={}
            for e in part.to_dict('records'):
                key=(int(e['h1_i']),int(e['h2_i']))
                # Each stage still verifies its signal timestamp and index.
                i=int(e['signal_i'])
                if not key[1]<=i<len(ts) or ts[i]!=int(e['close_ms']):raise ValueError('Timestamp de etapa incompatible')
                # Anchor metrics are stage-independent. Verify all anchor evidence on cache hits too.
                signature=tuple(e[x] for x in ('h1_ms','h2_ms','h1_price','h2_price','h1_rsi','h2_rsi','base_ms','base_price'))
                if key not in cache:cache[key]=(signature,anchor_geometry(bars,ts,e))
                if cache[key][0]!=signature:raise ValueError('Evidencia inconsistente entre etapas')
                rows.append(dict(event_id=e['event_id'],**cache[key][1]))
    return events.merge(pd.DataFrame(rows),on='event_id',how='left',validate='one_to_one')

def geometry_input(st,label,key,step=.1,help=None,default_max=10.):
    """Optional signed bounds (including zero), never silently constrain defaults."""
    a,b,c=st.columns([2,1,1]);mode=a.selectbox(label,['Sin filtro','Mínimo','Máximo','Rango'],key=key+'_mode',help=help)
    lo=b.number_input('Mín.',value=0.,step=step,key=key+'_lo') if mode in ('Mínimo','Rango') else None
    hi=c.number_input('Máx.',value=float(default_max),step=step,key=key+'_hi') if mode in ('Máximo','Rango') else None
    return lo,hi


def make_chart(grid,plan,e,pre=60,post=20,show_post=False,show_close_anchors=False):
    long=e.get('direction')=='LONG';col=2 if long else 1
    tf=int(e['tf']);bars,ts=aggregate(grid,plan['origin_ms'],tf);i=int(e['signal_i']);j=int(e['h1_i']);k=int(e['h2_i'])
    if not 0<=j<k<=i<len(ts) or ts[i]!=int(e['close_ms']) or ts[j]!=int(e['h1_ms']) or ts[k]!=int(e['h2_ms']):raise ValueError('Anclajes incompatibles')
    if not np.allclose([bars[j,col],bars[k,col],bars[j,6],bars[k,6]],[e['h1_price'],e['h2_price'],e['h1_rsi'],e['h2_rsi']],rtol=1e-9,atol=1e-9):raise ValueError('Evidencia no coincide')
    a=max(0,min(j-pre,i-pre));b=min(len(ts),i+1+(post if show_post else 0));x=pd.to_datetime(ts[a:b],unit='ms',utc=True);y=bars[a:b];dt=lambda t:pd.to_datetime(t,unit='ms',utc=True)
    f=make_subplots(rows=3,cols=1,shared_xaxes=True,row_heights=[.58,.17,.25],vertical_spacing=.035)
    f.add_trace(go.Candlestick(x=x,open=y[:,0],high=y[:,1],low=y[:,2],close=y[:,3],name='Precio'),row=1,col=1)
    f.add_trace(go.Bar(x=x,y=y[:,5],name='Volumen USDT',marker_color=np.where(y[:,3]>=y[:,0],'#26a69a','#ef5350')),row=2,col=1)
    f.add_trace(go.Scatter(x=x,y=y[:,6],name='RSI6',line=dict(color='#b18bda')),row=3,col=1)
    xx=[dt(ts[j]),dt(ts[k])]
    for row,yy in [(1,[bars[j,col],bars[k,col]]),(3,[bars[j,6],bars[k,6]])]:f.add_trace(go.Scatter(x=xx,y=yy,mode='lines+markers+text',text=['L1','L2'] if long else ['H1','H2'],textposition='bottom center' if long else 'top center',line=dict(color='#26a69a' if long else '#ef5350',dash='dash'),name='Anclajes'),row=row,col=1)
    if show_close_anchors:f.add_trace(go.Scatter(x=xx,y=[bars[j,3],bars[k,3]],mode='lines+markers',line=dict(color='#38bdf8',dash='dot'),name='Cierres L1/L2' if long else 'Cierres H1/H2'),row=1,col=1)
    for level in ((15,10,5,3,50) if long else (85,90,95,97,50)):f.add_hline(y=level,line_dash='dot',opacity=.35,row=3,col=1)
    f.add_vline(x=dt(ts[i]).to_pydatetime(),line_color='#e6ad42',line_dash='dash')
    if show_post and b>i+1:f.add_vrect(x0=dt(ts[i]).to_pydatetime(),x1=dt(ts[b-1]).to_pydatetime(),fillcolor='#16a878',opacity=.08,line_width=0)
    f.update_yaxes(range=[0,100],row=3,col=1);f.update_layout(template='plotly_dark',height=790,xaxis_rangeslider_visible=False,margin=dict(l=10,r=10,t=25,b=20),legend=dict(orientation='h'));return f

MATRIX_RUNS=ROOT/'reports/rsi_pump_matrix_v22'

def tf_label(tf):
    return {60:'1h',240:'4h',1440:'1d'}.get(int(tf),f'{int(tf)}m')

def filtered_post(path,ids,expected):
    parts=[];n=0;ids=set(map(str,ids))
    for chunk in pd.read_csv(Path(path)/'excursions.csv',chunksize=150000,dtype={'event_id':str}):
        n+=len(chunk);q=chunk[chunk.event_id.isin(ids)]
        if len(q):parts.append(q)
    if n!=expected:raise ValueError('Conteo POST incompatible')
    if not parts:return pd.DataFrame(columns=['event_id','status'])
    q=pd.concat(parts,ignore_index=True)
    if q.duplicated(['event_id','delay_bars','horizon_min']).any():raise ValueError('POST duplicado')
    return q

def render_matrix(st,runs,direction="SHORT"):
    with st.expander('Matriz cuantitativa V2.2 · mejores recorridos',expanded=False):
        paths=[x for x in sorted(MATRIX_RUNS.glob('*/summary.json')) if json.loads(x.read_text(encoding='utf-8')).get('direction','SHORT')==direction]
        if not paths:st.info('Ejecutá rsi_pump_matrix_v22 para generar las matrices offline.');return
        path=st.selectbox('Matriz',[x.parent for x in paths],format_func=lambda x:x.name,key='p22_matrix')
        try:
            m=json.loads((path/'summary.json').read_text(encoding='utf-8'))
            if m['version']!='PUMP_MATRIX_V22':raise ValueError('Matriz incompatible')
            if not m['matrix_rows']:st.info('Matriz sin configuraciones con señales.');return
            f=pd.read_csv(path/'matrix.csv')
            if len(f)!=m['matrix_rows']:raise ValueError('Conteo matriz incompatible')
        except Exception as ex:st.error(str(ex));return
        st.caption(f"Exploratoria · entrada teórica +{m['delay_bars']} vela(s) de 1m · objetivo {m['target_pct']}% · excursión adversa {m['adverse_pct']}%. Primer evento elegible por H1 y etapa. No son fills ni rentabilidad.")
        a,b,c=st.columns(3)
        tf=a.selectbox('TF matriz',['Todos']+sorted(f.tf.unique()),format_func=lambda x:x if x=='Todos' else tf_label(x),key='p22_mtf')
        stage=b.selectbox('Etapa matriz',['Todas']+sorted(f.stage.unique()),key='p22_mstage')
        horizon=c.selectbox('Horizonte POST (min)',sorted(f.horizon_min.unique()),key='p22_mhorizon')
        q=f[f.horizon_min==horizon]
        if tf!='Todos':q=q[q.tf==tf]
        if stage!='Todas':q=q[q.stage==stage]
        rank=st.selectbox('Ordenar por (tramo de exploración)', ['dev_mfe_med','dev_hit_target_pct','dev_hit_target_mae_le_pct','dev_return_mean'],format_func=lambda x:{'dev_mfe_med':'Mediana MFE','dev_hit_target_pct':'Frecuencia objetivo favorable','dev_hit_target_mae_le_pct':'Objetivo favorable con MAE acotada','dev_return_mean':'Retorno direccional al cierre (sin costes)'}[x],key='p22_rank')
        minimum=st.number_input('Mínimo evaluables en exploración',min_value=1,value=int(m['min_dev']),step=10,key='p22_min_n')
        q=q[q.dev_evaluable>=minimum].sort_values([rank,'dev_evaluable'],ascending=False)
        q=q.reset_index(drop=True)
        st.caption('Ranking en primeros 2/3 del histórico. Último 1/3 se muestra como comprobación exploratoria, no validación independiente. El objetivo con MAE acotada no establece orden TP/SL.')
        cols=['tf','stage','horizon_min','pump_min','rsi_max' if direction=='LONG' else 'rsi_min','delta_min','height_min','gap_min','gap_max','pullback_min','volume_min','confluence_1m','raw_signals','unique_h1','all_evaluable','all_mfe_med','all_mae_med','dev_evaluable','dev_mfe_med','dev_mae_med','dev_hit_target_pct','dev_hit_target_mae_le_pct','dev_return_mean','check_evaluable','check_mfe_med','check_mae_med','check_hit_target_pct','check_return_mean','sample_ok']
        st.dataframe(q[cols].head(100).rename(columns={'pump_min':'dump_min'} if direction=='LONG' else {}),hide_index=True,use_container_width=True)
        st.download_button('Descargar matriz filtrada CSV',q.to_csv(index=False),'pump_matrix_filtered.csv','text/csv',key='p22_download')
        ref=f[(f.reference_p01==True)&(f.horizon_min==horizon)]
        if len(ref):st.markdown('**Referencia P01-L · 3m CONFIRM_1 · dump 5% · RSI ≤ 15 · delta 5**' if direction=='LONG' else '**Referencia P01 · 3m CONFIRM_1 · pump 5% · RSI 85 · delta 5**');st.dataframe(ref[cols].rename(columns={'pump_min':'dump_min'} if direction=='LONG' else {}),hide_index=True,use_container_width=True)
        if len(q):
            k=st.number_input('Fila del ranking para inspeccionar (1 = primera)',min_value=1,max_value=int(len(q)),value=1,step=1,key='p22_pick')
            row=q.iloc[min(int(k)-1,len(q)-1)]
            if st.button('Aplicar configuración al inspector',key='p22_apply'):
                # Select matching source run by TF and dataset identity, never another run silently.
                available=[]
                for x in runs:
                    if not any(v['name']==x.parent.name and v['summary_sha256']==hashlib.sha256(x.read_bytes()).hexdigest() for v in m['runs']):continue
                    ss=json.loads(x.read_text(encoding='utf-8'))
                    if ss['dataset_sha256']==m['dataset_sha256'] and int(row.tf) in ss['tfs']:available.append(x.parent)
                if len(available)!=1:st.warning('No se encuentra un run compatible para esta configuración.');return
                st.session_state['pump_v2_run']=available[0]
                for name,value in {'p22_tf':int(row.tf),'p22_stage':row.stage,'p22_pump':float(row.pump_min),'p22_delta':float(row.delta_min),('p23_lo' if direction=='LONG' else 'p22_hi'):float(row.rsi_max if direction=='LONG' else row.rsi_min),'p22_vol':float(row.volume_min),'pump_v2_conf':bool(row.confluence_1m),'pump_v2_symbol':'Todos','p21_advanced':False,'pump_v2_show':False}.items():st.session_state[name]=value
                for name in BASIC_GEOMETRY+('delta_rsi',)+ADVANCED_GEOMETRY:st.session_state['p21_'+name+'_mode']='Sin filtro'
                for name,lo,hi in [('height_wick_pct',row.height_min,None),('gap_bars',row.gap_min,row.gap_max)]+([('pullback_pct',row.pullback_min,None)] if row.pullback_min>0 else []):
                    st.session_state['p21_'+name+'_mode']='Rango' if hi is not None else 'Mínimo';st.session_state['p21_'+name+'_lo']=float(lo)
                    if hi is not None:st.session_state['p21_'+name+'_hi']=float(hi)
                # Inspector still shows all matching events; matrix deduplicates per H1.
                st.success('Perfil aplicado. El inspector conserva todos los eventos coincidentes; la matriz deduplica por H1.')

def render_pump_divergence():
    import streamlit as st
    st.subheader('Extreme Long / Short Lab V2.2-L · Pump & Dump Divergence')
    st.caption('Investigación offline. Formación causal al cierre; segundo anclaje provisional. Excursiones, no ejecuciones ni rentabilidad.')
    direction=st.radio('Dirección',['SHORT','LONG'],horizontal=True,key='p23_direction');long=direction=='LONG';anchors='L1–L2' if long else 'H1–H2'
    runs=[p for p in sorted(RUNS.glob('*/summary.json')) if json.loads(p.read_text(encoding='utf-8')).get('direction','SHORT')==direction]
    if not runs:st.info('Ejecutá primero el auditor con --direction '+direction+' sobre el histórico V351.');return
    render_matrix(st,runs,direction)
    if long and st.button('Aplicar P02-L · Dump 10% / RSI ≤ 5 / Delta 5',key='p23_p02l'):
        eligible_runs=[x.parent for x in runs if 1 in json.loads(x.read_text(encoding='utf-8'))['tfs']]
        if not eligible_runs:st.warning('No hay un histórico LONG de 1m. Ejecutá el auditor primero.')
        else:
            st.session_state['pump_v2_run']=eligible_runs[0]
            for name,value in {'p22_tf':1,'p22_stage':'FORMATION','p22_pump':10.,'p22_delta':5.,'p23_lo':5.,'p22_vol':0.,'pump_v2_conf':False,'pump_v2_symbol':'Todos','p21_advanced':False,'pump_v2_show':False}.items():st.session_state[name]=value
            for name in BASIC_GEOMETRY+('delta_rsi',)+ADVANCED_GEOMETRY:st.session_state['p21_'+name+'_mode']='Sin filtro'
            st.session_state['p21_height_wick_pct_mode']='Mínimo';st.session_state['p21_height_wick_pct_lo']=.5
    if st.session_state.get('pump_v2_run') not in [p.parent for p in runs]:st.session_state['pump_v2_run']=runs[0].parent
    path=st.selectbox('Investigación V2',[p.parent for p in runs],format_func=lambda p:p.name,key='pump_v2_run')
    try:s,plan,ev,post,coh=read_run(path,DATASET,load_post=False)
    except Exception as e:st.error(str(e));return
    st.dataframe(pd.DataFrame(s['counts']),hide_index=True,use_container_width=True)
    if ev.empty:st.info('Sin señales.');return
    tf_options=sorted(s['tfs']);stage_options=sorted(ev.stage.unique())
    for key,opts,default in [('p22_tf',tf_options,3),('p22_stage',stage_options,'FORMATION')]:
        if st.session_state.get(key) not in opts:st.session_state[key]=default if default in opts else opts[0]
    a,b,c=st.columns(3);tf=a.selectbox('Timeframe',tf_options,format_func=tf_label,key='p22_tf');stage=b.selectbox('Etapa',stage_options,key='p22_stage');pump=c.number_input('Dump mínimo (%)' if long else 'Pump mínimo (%)',min_value=0.,value=2.,step=1.,key='p22_pump')
    a,b,c=st.columns(3);delta=a.number_input('Delta RSI mínimo',min_value=0.,value=3.,step=1.,key='p22_delta');hi=b.number_input('RSI L1 máximo' if long else 'RSI H1 mínimo',min_value=0.,max_value=100.,value=15. if long else 85.,step=1.,key='p23_lo' if long else 'p22_hi');vol=c.number_input('Volumen relativo mínimo (0 = todos)',min_value=0.,value=0.,step=.5,key='p22_vol')
    if tf>15:st.caption(f'TF superior: base efectiva {max(1,60//int(tf))*int(tf)} min; 50 velas RSI válidas previas a H1. En 1d se necesita más histórico.')
    filtered=ev[(ev.tf==tf)&(ev.stage==stage)&(ev.pump_pct>=pump)&(ev.delta_rsi>=delta)&((ev.h1_rsi<=hi) if long else (ev.h1_rsi>=hi))]
    if vol>0:filtered=filtered[filtered.relative_quote_volume>=vol]
    if st.checkbox('Confluencia: formación 1m en últimos 5 minutos',key='pump_v2_conf'):filtered=filtered[filtered.confluence_1m_5min.astype(str).str.lower()=='true']
    options=['Todos']+sorted(filtered.symbol.unique())
    if st.session_state.get('pump_v2_symbol') not in options:st.session_state['pump_v2_symbol']='Todos'
    sy=st.selectbox('Símbolo',options,key='pump_v2_symbol')
    if sy!='Todos':filtered=filtered[filtered.symbol==sy]
    # Fast filters on persisted V2 rows, followed by optional read-only OHLC enrichment.
    before=len(filtered)
    try:filtered=basic_geometry(filtered)
    except ValueError as ex:st.error(str(ex));return
    with st.expander(f'Geometría {anchors} · altura, distancia e impulsos',expanded=True):
        st.caption('Filtros inclusivos; no cambian las detecciones V2. Distancia entre los dos anclajes, no hasta la confirmación.')
        bounds={}
        for key,label,step in [('height_wick_pct',f'Altura {anchors} por mechas (%)',.1),('gap_bars','Separación (velas)',1.),('gap_minutes','Separación (minutos)',1.),('pullback_pct','Retroceso intermedio (%)',.1),('slope_wick_pct_min','Pendiente mechas (%/min)',.01),('delta_rsi','Diferencia RSI (puntos)',1.)]:
            bounds[key]=geometry_input(st,label,'p21_'+key,step,default_max={'gap_bars':20,'gap_minutes':20*int(tf),'delta_rsi':100,'slope_wick_pct_min':5}.get(key,10))
        try:filtered=apply_geometry_bounds(filtered,bounds)
        except ValueError as ex:st.warning(str(ex));return
        advanced=st.checkbox('Calcular geometría avanzada desde NPZ (cierres, TR14 e impulsos)',key='p21_advanced')
        if advanced and not filtered.empty:
            try:
                # Cache depends on evidence rows and source file stats, so filter changes or changed files cannot reuse stale evidence.
                signatures=tuple((x,tuple((q.stat().st_size,q.stat().st_mtime_ns) for q in (DATASET/(x+'.npz'),DATASET/(x+'.json')))) for x in sorted(filtered.symbol.unique()))
                @st.cache_data(show_spinner=False,max_entries=3,ttl=600)
                def cached_geometry(events,dataset,plan,source_signatures):
                    return enrich_geometry(events,dataset,plan)
                with st.spinner('Reconstruyendo geometría PRE de los candidatos filtrados…'):
                    filtered=cached_geometry(filtered,str(DATASET),plan,signatures)
                extra={}
                for key,label,step in [('height_close_pct','Altura entre cierres (%)',.1),('slope_close_pct_min','Pendiente cierres (%/min)',.01),('height_wick_tr14','Altura mechas / TR14 PRE',.1),('height_close_tr14','Altura cierres / TR14 PRE',.1),('first_impulse_pct','Primer impulso base → L1 (%)' if long else 'Primer impulso base → H1 (%)',.1),('second_impulse_pct','Segundo impulso pico → L2 (%)' if long else 'Segundo impulso valle → H2 (%)',.1),('impulse_ratio','Relación segundo / primer impulso',.1)]:
                    extra[key]=geometry_input(st,label,'p21_'+key,step,default_max={'slope_close_pct_min':5,'impulse_ratio':5,'first_impulse_pct':30,'second_impulse_pct':30}.get(key,10))
                filtered=apply_geometry_bounds(filtered,extra)
                st.caption('TR14: media simple de los 14 rangos verdaderos antes de H1. Cierres de los mismos anclajes, no nuevos pivotes. Métricas desconocidas no cumplen filtros activos.')
            except Exception as ex:st.error(f'Geometría avanzada: {ex}');return
        st.write(f'Geometría: {len(filtered):,} / {before:,} eventos después de filtros anteriores.')
    st.write(f'{len(filtered)} eventos filtrados.');show=st.checkbox('Mostrar POST (desactivar para evaluación PRE ciega)',value=False,key='pump_v2_show')
    if filtered.empty:return
    filtered=filtered.sort_values(['close_ms','symbol']);ids=filtered.event_id.tolist();e=filtered.set_index('event_id',drop=False)
    selected=st.selectbox('Inspeccionar evento',ids,format_func=lambda x:f"{e.loc[x,'symbol']} · {pd.to_datetime(e.loc[x,'close_ms'],unit='ms',utc=True):%Y-%m-%d %H:%M} UTC · {'dump' if long else 'pump'} {e.loc[x,'pump_pct']:.2f}%",key='pump_v2_event');case=e.loc[selected].to_dict()
    a,b=st.columns(2);pre=a.slider('Velas antes de L1' if long else 'Velas antes de H1',10,120,40);n=b.slider('Velas POST',5,60,20)
    close_anchors=st.checkbox(f'Superponer altura entre cierres {anchors}',value=False,key='p21_close_anchors')
    try:
        grid,_=load_symbol(DATASET,plan,case['symbol']);bars,ts=aggregate(grid,plan['origin_ms'],int(case['tf']));case.update(anchor_geometry(bars,ts,case));fig=make_chart(grid,plan,case,pre,n,show,close_anchors);st.plotly_chart(fig,use_container_width=True)
    except Exception as ex:st.error(str(ex));return
    labels={'h1_rsi':'l1_rsi','h2_rsi':'l2_rsi','pump_pct':'dump_pct'} if long else {}
    st.json({labels.get(k,k):case[k] for k in ('h1_rsi','h2_rsi','delta_rsi','pump_pct','extension_pct','relative_quote_volume','pullback_pct','ma25_distance_pct','prior_1m_formation_age_min') if pd.notna(case.get(k))})
    st.markdown('**Geometría PRE del caso**')
    st.dataframe(pd.DataFrame([{'Métrica':k,'Valor':case.get(k)} for k in BASIC_GEOMETRY+ADVANCED_GEOMETRY]),hide_index=True,use_container_width=True)
    if show:
        try:post=filtered_post(path,ids,s['outcome_count'])
        except Exception as ex:st.error(str(ex));return
        st.dataframe(post[post.event_id==selected],hide_index=True,use_container_width=True)
        # Recompute filtered cohort, rather than show unfiltered summary as if filtered.
        q=post[(post.event_id.isin(ids))&(post.status=='OK')]
        if len(q):st.dataframe(q.groupby(['delay_bars','horizon_min']).agg(n=('mfe_pct','size'),mfe_med=('mfe_pct','median'),mae_med=('mae_pct','median'),hit_03=('mfe_pct',lambda x:100*(x>=.3).mean())).reset_index(),hide_index=True,use_container_width=True)
        st.caption('MFE/MAE desde primera apertura 1m o una vela después; no implica TP antes de SL.')
