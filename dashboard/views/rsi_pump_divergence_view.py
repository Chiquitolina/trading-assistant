"""Read-only inspector of Pump Divergence V2; no production reads/writes."""
from pathlib import Path
import json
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

def read_run(path,dataset):
    path,dataset=Path(path),Path(dataset);s=json.loads((path/'summary.json').read_text());p=json.loads((dataset/'plan.json').read_text())
    if s['version']!=VERSION or s['mode']!=MODE or (dataset/'.fetch.lock').exists():raise ValueError('Run incompatible')
    if any(s[k]!=p[k] for k in ('start_ms','end_ms')) or not set(s['symbols'])<=set(p['symbols']):raise ValueError('Plan incompatible')
    hashes={x:json.loads((dataset/(x+'.json')).read_text())['sha256'] for x in s['symbols']}
    if digest(p,hashes)!=s['dataset_sha256']:raise ValueError('Dataset distinto')
    ev=pd.read_csv(path/'signals.csv');post=pd.read_csv(path/'excursions.csv');coh=pd.read_csv(path/'cohorts.csv')
    if len(ev)!=s['event_count'] or len(post)!=s['outcome_count'] or ev.event_id.duplicated().any() or post.duplicated(['event_id','delay_bars','horizon_min']).any() or not set(post.event_id)<=set(ev.event_id):raise ValueError('Identidades/conteos incompatibles')
    return s,p,ev,post,coh

def make_chart(grid,plan,e,pre=60,post=20,show_post=False):
    tf=int(e['tf']);bars,ts=aggregate(grid,plan['origin_ms'],tf);i=int(e['signal_i']);j=int(e['h1_i']);k=int(e['h2_i'])
    if not 0<=j<k<=i<len(ts) or ts[i]!=int(e['close_ms']) or ts[j]!=int(e['h1_ms']) or ts[k]!=int(e['h2_ms']):raise ValueError('Anclajes incompatibles')
    if not np.allclose([bars[j,1],bars[k,1],bars[j,6],bars[k,6]],[e['h1_price'],e['h2_price'],e['h1_rsi'],e['h2_rsi']],rtol=1e-9,atol=1e-9):raise ValueError('Evidencia no coincide')
    a=max(0,min(j-pre,i-pre));b=min(len(ts),i+1+(post if show_post else 0));x=pd.to_datetime(ts[a:b],unit='ms',utc=True);y=bars[a:b];dt=lambda t:pd.to_datetime(t,unit='ms',utc=True)
    f=make_subplots(rows=3,cols=1,shared_xaxes=True,row_heights=[.58,.17,.25],vertical_spacing=.035)
    f.add_trace(go.Candlestick(x=x,open=y[:,0],high=y[:,1],low=y[:,2],close=y[:,3],name='Precio'),row=1,col=1)
    f.add_trace(go.Bar(x=x,y=y[:,5],name='Volumen USDT',marker_color=np.where(y[:,3]>=y[:,0],'#26a69a','#ef5350')),row=2,col=1)
    f.add_trace(go.Scatter(x=x,y=y[:,6],name='RSI6',line=dict(color='#b18bda')),row=3,col=1)
    xx=[dt(ts[j]),dt(ts[k])]
    for row,yy in [(1,[bars[j,1],bars[k,1]]),(3,[bars[j,6],bars[k,6]])]:f.add_trace(go.Scatter(x=xx,y=yy,mode='lines+markers+text',text=['H1','H2'],textposition='top center',line=dict(color='#ef5350',dash='dash'),name='Anclajes'),row=row,col=1)
    for level in (85,90,95,97,50):f.add_hline(y=level,line_dash='dot',opacity=.35,row=3,col=1)
    f.add_vline(x=dt(ts[i]).to_pydatetime(),line_color='#e6ad42',line_dash='dash')
    if show_post and b>i+1:f.add_vrect(x0=dt(ts[i]).to_pydatetime(),x1=dt(ts[b-1]).to_pydatetime(),fillcolor='#16a878',opacity=.08,line_width=0)
    f.update_yaxes(range=[0,100],row=3,col=1);f.update_layout(template='plotly_dark',height=790,xaxis_rangeslider_visible=False,margin=dict(l=10,r=10,t=25,b=20),legend=dict(orientation='h'));return f

def render_pump_divergence():
    import streamlit as st
    st.subheader('Extreme Short Lab V2 · Pump & Divergence')
    st.caption('Investigación offline. Formación causal al cierre; H2 provisional. Excursiones, no ejecuciones ni rentabilidad.')
    runs=sorted(p for p in RUNS.glob('*/summary.json'))
    if not runs:st.info('Ejecutá primero el auditor V2 sobre el histórico V351.');return
    path=st.selectbox('Investigación V2',[p.parent for p in runs],format_func=lambda p:p.name,key='pump_v2_run')
    try:s,plan,ev,post,coh=read_run(path,DATASET)
    except Exception as e:st.error(str(e));return
    st.dataframe(pd.DataFrame(s['counts']),hide_index=True,use_container_width=True)
    if ev.empty:st.info('Sin señales.');return
    a,b,c=st.columns(3);tf=a.selectbox('Timeframe',sorted(ev.tf.unique()),index=list(sorted(ev.tf.unique())).index(3) if 3 in set(ev.tf) else 0);stage=b.selectbox('Etapa',sorted(ev.stage.unique()),index=list(sorted(ev.stage.unique())).index('FORMATION') if 'FORMATION' in set(ev.stage) else 0);pump=c.number_input('Pump mínimo (%)',min_value=0.,value=2.,step=1.)
    a,b,c=st.columns(3);delta=a.number_input('Delta RSI mínimo',min_value=0.,value=3.,step=1.);hi=b.number_input('RSI H1 mínimo',min_value=0.,max_value=100.,value=85.,step=1.);vol=c.number_input('Volumen relativo mínimo (0 = todos)',min_value=0.,value=0.,step=.5)
    filtered=ev[(ev.tf==tf)&(ev.stage==stage)&(ev.pump_pct>=pump)&(ev.delta_rsi>=delta)&(ev.h1_rsi>=hi)]
    if vol>0:filtered=filtered[filtered.relative_quote_volume>=vol]
    if st.checkbox('Confluencia: formación 1m en últimos 5 minutos',key='pump_v2_conf'):filtered=filtered[filtered.confluence_1m_5min.astype(str).str.lower()=='true']
    sy=st.selectbox('Símbolo',['Todos']+sorted(filtered.symbol.unique()),key='pump_v2_symbol')
    if sy!='Todos':filtered=filtered[filtered.symbol==sy]
    st.write(f'{len(filtered)} eventos filtrados.');show=st.checkbox('Mostrar POST (desactivar para evaluación PRE ciega)',value=False,key='pump_v2_show')
    if filtered.empty:return
    filtered=filtered.sort_values(['close_ms','symbol']);ids=filtered.event_id.tolist();e=filtered.set_index('event_id',drop=False)
    selected=st.selectbox('Inspeccionar evento',ids,format_func=lambda x:f"{e.loc[x,'symbol']} · {pd.to_datetime(e.loc[x,'close_ms'],unit='ms',utc=True):%Y-%m-%d %H:%M} UTC · pump {e.loc[x,'pump_pct']:.2f}%",key='pump_v2_event');case=e.loc[selected].to_dict()
    a,b=st.columns(2);pre=a.slider('Velas antes de H1',10,120,40);n=b.slider('Velas POST',5,60,20)
    try:grid,_=load_symbol(DATASET,plan,case['symbol']);fig=make_chart(grid,plan,case,pre,n,show);st.plotly_chart(fig,use_container_width=True)
    except Exception as ex:st.error(str(ex));return
    st.json({k:case[k] for k in ('h1_rsi','h2_rsi','delta_rsi','pump_pct','extension_pct','relative_quote_volume','pullback_pct','ma25_distance_pct','prior_1m_formation_age_min') if pd.notna(case.get(k))})
    if show:
        st.dataframe(post[post.event_id==selected],hide_index=True,use_container_width=True)
        # Recompute filtered cohort, rather than show unfiltered summary as if filtered.
        q=post[(post.event_id.isin(ids))&(post.status=='OK')]
        if len(q):st.dataframe(q.groupby(['delay_bars','horizon_min']).agg(n=('mfe_pct','size'),mfe_med=('mfe_pct','median'),mae_med=('mae_pct','median'),hit_03=('mfe_pct',lambda x:100*(x>=.3).mean())).reset_index(),hide_index=True,use_container_width=True)
        st.caption('MFE/MAE desde primera apertura 1m o una vela después; no implica TP antes de SL.')
