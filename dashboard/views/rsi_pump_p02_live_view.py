"""Read-only P02 inspector, within the existing live exhaustion fragment."""
import json,time
from datetime import datetime,timezone
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data.rsi_pump_p02_live_v1 import KEY,RECENT,fresh
from engine.live.data.redis_market_data_protocol import STATUS_KEY,HEARTBEAT_KEY,REPLAY_CLOCK_KEY

def date(ms): return datetime.fromtimestamp(ms/1000,timezone.utc)

def make_chart(e,post=None):
    b=e['evidence']+list(post or []); x=[date(v['timestamp']) for v in b]
    f=make_subplots(rows=3,cols=1,shared_xaxes=True,row_heights=[.59,.15,.26],vertical_spacing=.035)
    f.add_trace(go.Candlestick(x=x,open=[v['open'] for v in b],high=[v['high'] for v in b],low=[v['low'] for v in b],close=[v['close'] for v in b],name='Precio'),row=1,col=1)
    f.add_trace(go.Bar(x=x,y=[v['volume'] for v in b],name='Volumen',marker_color=['#26a69a' if v['close']>=v['open'] else '#ef5350' for v in b]),row=2,col=1)
    f.add_trace(go.Scatter(x=x,y=[v['rsi'] for v in b],name='RSI6',line=dict(color='#b18bda')),row=3,col=1)
    ax=[date(e['h1_ms']),date(e['h2_ms'])]
    for row,ys in [(1,[e['h1_price'],e['h2_price']]),(3,[e['h1_rsi'],e['h2_rsi']])]:
        f.add_trace(go.Scatter(x=ax,y=ys,mode='lines+markers+text',text=['H1','H2'],textposition='top center',line=dict(color='#ef5350',dash='dash'),name='H1–H2'),row=row,col=1)
    f.add_hline(y=95,line_dash='dot',row=3,col=1);f.add_hline(y=85,line_dash='dot',row=3,col=1)
    for row in (1,2,3): f.add_vline(x=date(e['close_ms']).timestamp()*1000,line_dash='dash',line_color='#e6ad42',row=row,col=1)
    f.update_yaxes(range=[0,105],row=3,col=1);f.update_xaxes(rangeslider_visible=False);f.update_layout(height=700,template='plotly_dark',showlegend=False,margin=dict(l=15,r=15,t=20,b=15))
    return f

def _render_recent(host,port,db):
    import redis,streamlit as st
    st.markdown('## Pump Divergence P02 · Live research')
    st.caption('SHORT experimental · 1m · RSI6 · FORMATION al cierre. Pump ≥10%, RSI H1 ≥95, ΔRSI ≥5, HH ≥0,5%, separación 2–20 velas. Sin filtros de volumen o confluencia.')
    st.caption('Misma lógica V2 antes de filtrar P02. Una primera formación elegible por H1 dentro del buffer. Sin órdenes. Ventana reciente de Redis, PRE únicamente.')
    lookback=st.slider('Últimos cierres P02',1,RECENT,RECENT,key='p02_live_recent')
    query=st.text_input('Símbolo P02',key='p02_live_symbol').strip().upper()
    try:
        r=redis.Redis(host=host,port=port,db=db,decode_responses=True,socket_timeout=5,socket_connect_timeout=3)
        raw=r.mget([KEY,'rsi-market:v343:health',STATUS_KEY,HEARTBEAT_KEY,REPLAY_CLOCK_KEY]);snap,health,producer=[json.loads(x) if x else {} for x in raw[:3]]
    except (redis.RedisError,ValueError) as ex:
        st.warning(f'P02 Redis no disponible: {ex}');return
    if not fresh(snap,health,producer,raw[3],raw[4],int(time.time()*1000)):
        st.info('Esperando snapshot P02 del último cierre y del productor/worker actuales. No se muestran snapshots antiguos como actuales.');return
    if snap.get('bootstrap'):st.warning('Primer snapshot de arranque: los eventos se reconstruyen desde el buffer, no prueban observación original en vivo.')
    st.caption(f'Cierre {date(snap["close_ms"]):%d/%m %H:%M:%S UTC} · Evaluables {snap["eligible"]}/{snap["expected"]} · {snap["counts"]}')
    if snap['eligible']!=snap['expected']:st.warning('Cobertura parcial: falta historial válido en algunos símbolos; ausencia de candidato no equivale a ausencia de señal.')
    events=[e for e in snap['events'] if e['age_bars']<lookback and query in e['symbol']]
    a,b,c=st.columns(3);a.metric('Nuevas en último cierre',sum(e['age_bars']==0 for e in events));b.metric('Formaciones recientes',len(events));c.metric('Activos únicos',len({e['symbol'] for e in events}))
    if not events:st.info('Sin formaciones P02 en la ventana seleccionada.');return
    table=pd.DataFrame([{k:e[k] for k in ('symbol','event_id','age_bars','pump_pct','h1_rsi','h2_rsi','delta_rsi','extension_pct','gap_bars','pullback_pct','signal_price')}|{'formation_utc':date(e['close_ms']).isoformat()} for e in events]);st.dataframe(table.drop(columns='event_id').round(4),hide_index=True,width='stretch')
    st.download_button('Descargar candidatos P02',table.to_csv(index=False).encode(),'pump_p02_live.csv','text/csv',key='p02_live_csv')
    by_id={e['event_id']:e for e in events};ids=list(by_id)
    if st.session_state.get('p02_live_event') not in by_id:st.session_state['p02_live_event']=ids[0]
    chosen=st.selectbox('Inspeccionar formación P02',ids,format_func=lambda k:f'{by_id[k]["symbol"]} · {date(by_id[k]["close_ms"]):%d/%m %H:%M UTC}',key='p02_live_event')
    e=by_id[chosen];st.caption('Evidencia PRE hasta el cierre de formación. No representa una posición ejecutada.');st.plotly_chart(make_chart(e),use_container_width=True,key='p02_live_chart')


def render_p02(host,port,db):
    import streamlit as st
    mode=st.radio('Vista P02',['En vivo','Registro prospectivo'],horizontal=True,key='p02_v2_mode')
    if mode=='En vivo':
        _render_recent(host,port,db);return
    from engine.live.data.rsi_pump_p02_registry_v2 import read_events,read_post,excursions,transitions,PATH
    import sqlite3
    st.markdown('## P02 · Registro prospectivo V2')
    st.caption('Sólo nuevas señales publicadas y capturadas por el carril de investigación; excluye arranque y señales retrospectivas. Sin operaciones ni fills.')
    st.caption(f'Base: {PATH.name} · últimas 500 detecciones')
    try: events=read_events()
    except (sqlite3.Error,ValueError) as ex:
        st.warning(f'Registro no disponible: {ex}');return
    if not events:
        st.info('Todavía no hay detecciones prospectivas persistidas.');return
    query=st.text_input('Símbolo (registro)',key='p02_v2_query').strip().upper()
    state=st.selectbox('Seguimiento',['Todos','TRACKING','COMPLETED','INCOMPLETE'],key='p02_v2_state')
    events=[e for e in events if query in e['symbol'] and (state=='Todos' or e['post_state']==state)]
    if not events:st.info('Sin coincidencias.');return
    table=pd.DataFrame([dict(symbol=e['symbol'],fecha_utc=date(e['close_ms']).isoformat(),publicacion_ms=e['published_ms']-e['close_ms'],pump_pct=e['pump_pct'],delta_rsi=e['delta_rsi'],estado=e['post_state'],post=e['post_count'],reason=e['post_reason']) for e in events]);st.dataframe(table,hide_index=True,width='stretch')
    ids={e['event_id']:e for e in events};key='p02_v2_event'
    if st.session_state.get(key) not in ids:st.session_state[key]=next(iter(ids))
    e=ids[st.selectbox('Evento P02 persistido',list(ids),format_func=lambda k:f'{ids[k]["symbol"]} · {date(ids[k]["close_ms"]):%d/%m %H:%M UTC}',key=key)]
    show=st.checkbox('Mostrar POST y resultados',value=False,key='p02_v2_post')
    if not show:
        st.plotly_chart(make_chart(e),use_container_width=True,key='p02_v2_chart_pre');return
    try: post=read_post(e['event_id'])
    except sqlite3.Error as ex:st.warning(str(ex));return
    st.caption(f'{len(post)}/120 velas consecutivas · {e["post_state"]} · {e["post_reason"] or ""}')
    if post:
        n=st.slider('Velas POST visibles',1,120,120,key='p02_v2_bars')
        fig=make_chart(e,post[:n]);st.plotly_chart(fig,use_container_width=True,key='p02_v2_chart_post')
        st.markdown('**Transiciones estructurales**')
        ts=transitions(e,post);st.dataframe(pd.DataFrame([dict(stage=x['stage'],utc=date(x['close_ms']).isoformat()) for x in ts]),hide_index=True)
        st.markdown('**Excursiones SHORT (no fills)**')
        st.caption('SIGNAL_NEXT_OPEN es teórica. AFTER_PUBLISH_OPEN comienza en la primera apertura estrictamente posterior al ACK Redis. Sólo horizontes completos.')
        st.dataframe(pd.DataFrame(excursions(e,post,e['published_ms'])),hide_index=True)
    else:st.plotly_chart(make_chart(e),use_container_width=True,key='p02_v2_chart_empty')
