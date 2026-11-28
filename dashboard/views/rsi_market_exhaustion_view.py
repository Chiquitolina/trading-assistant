"""V3 live scanner UI, reading only the worker's completed snapshots."""
import json
import time
from datetime import datetime, timezone

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import redis
import streamlit as st

from engine.live.data.redis_market_data_protocol import STATUS_KEY, HEARTBEAT_KEY, REPLAY_CLOCK_KEY, history_key
from engine.live.data.rsi_market_core import PERIODS, PREFIX, TF_MS, boundary, closed_suffix, wilder
from engine.live.data.rsi_market_exhaustion import exhaustion_key, matches, RECENT, RADIUS, MIN_SEP, MAX_SPAN, MIN_PRICE_PCT, MIN_RSI_DIFF, PLATEAU_TOL

KINDS = {'BEARISH_DIVERGENCE':'Divergencia bajista','BULLISH_DIVERGENCE':'Divergencia alcista',
         'UPPER_PLATEAU':'Meseta superior','LOWER_PLATEAU':'Meseta inferior'}


def date(ms):
    return datetime.fromtimestamp(ms/1000,timezone.utc).strftime('%d/%m %H:%M UTC')


def fresh(snap, tf, source, now):
    return bool(snap and snap.get('version')==3 and snap.get('tf')==tf and snap.get('source_id')==source and snap.get('close_ms')==boundary(now,tf))


@st.fragment(run_every=5)
def render_exhaustion(host='127.0.0.1',port=6379,db=0):
    st.markdown('## RSI Exhaustion Scanner · V3')
    st.caption('Candidatos estructurales confirmados al cierre · No son entradas ni señales de rentabilidad validada.')
    c1,c2,c3,c4=st.columns(4)
    tf=c1.selectbox('Timeframe',list(TF_MS),key='rsi_ex_tf')
    period=c2.selectbox('RSI',PERIODS,key='rsi_ex_period')
    low=c3.number_input('Sobreventa',min_value=1,max_value=39,value=15 if period==6 else 30,key=f'rsi_ex_low_{period}')
    high=c4.number_input('Sobrecompra',min_value=61,max_value=99,value=85 if period==6 else 70,key=f'rsi_ex_high_{period}')
    a,b,c=st.columns([2,1,1]); lookback=a.slider('Últimos cierres (confirmación)',1,RECENT,12,key='rsi_ex_recent'); query=b.text_input('Símbolo',key='rsi_ex_symbol').strip().upper(); all_extreme=c.checkbox('Todos los pivotes extremos',key='rsi_ex_all',help='Para divergencias: por defecto solo el primer pivote debe ser extremo. Las mesetas siempre requieren los tres.')
    kinds=st.multiselect('Mecanismo',list(KINDS),default=list(KINDS),format_func=KINDS.get,key='rsi_ex_kinds')
    client=redis.Redis(host=host,port=port,db=db,decode_responses=True,socket_timeout=5,socket_connect_timeout=3)
    try:
        raw=client.mget([f'{PREFIX}:status',STATUS_KEY,HEARTBEAT_KEY,REPLAY_CLOCK_KEY,exhaustion_key(tf)])
        worker,producer=(json.loads(x) if x else {} for x in raw[:2]); snap=json.loads(raw[4]) if raw[4] else None
    except (redis.RedisError,ValueError) as exc:
        st.error(f'No se pudo consultar Redis: {exc}'); return
    if raw[3] or not raw[2] or producer.get('phase')!='READY' or not producer.get('running') or worker.get('phase')!='RUNNING' or worker.get('source_id')!=producer.get('service_id'):
        st.warning('Productor o worker no disponible en vivo (incluye replay).'); return
    if not worker.get('exhaustion_enabled'):
        st.info('V3 no está habilitada en el worker RSI. Revisar despliegue y reiniciar rsi-market-v1.'); return
    if tf not in worker.get('active_tfs',[]):
        st.info(f'{tf} no disponible en el productor.'); return
    now=int(time.time()*1000)
    if not fresh(snap,tf,producer.get('service_id'),now):
        st.info('Esperando el scanner del último cierre. No se muestran snapshots atrasados como actuales.'); return
    eligible=snap['eligible'][str(period)]
    events=[e for e in snap['events'] if matches(e,period,low,high,lookback,all_extreme) and e['kind'] in kinds and query in e['symbol']]
    st.caption(f'Cierre {date(snap["close_ms"])} · Próximo {date(snap["close_ms"]+TF_MS[tf])} · Historial recibido {snap["scanned"]}/{snap["expected"]} · Evaluables RSI {period}: {eligible}/{snap["expected"]}')
    if eligible<snap['expected']: st.warning('Cobertura parcial: faltan velas o calentamiento suficiente. Sin datos no equivale a ausencia de eventos.')
    cols=st.columns(4)
    for col,(kind,label) in zip(cols,KINDS.items()): col.metric(label,sum(e['kind']==kind for e in events))
    st.caption(f'{len(events)} eventos · {len(set(e["symbol"] for e in events))} activos únicos · Un activo puede tener múltiples eventos.')
    with st.expander('Reglas del detector'):
        st.write(f'Pivotes RSI estrictos ±{RADIUS} velas; confirmación {RADIUS} velas después. Precio: extremo high/low dentro de la ventana del pivote. Pivotes consecutivos del mismo lado, separación mínima {MIN_SEP}, extensión máxima {MAX_SPAN} velas. Avance de precio ≥{MIN_PRICE_PCT}% por tramo de meseta o entre los dos puntos de divergencia; divergencia RSI ≥{MIN_RSI_DIFF} puntos; rango de meseta ≤{PLATEAU_TOL} puntos. No se buscan combinaciones arbitrarias de pivotes ni se predice reversión.')
        st.write('Los filtros de extremos no modifican la geometría. La primera vela extrema basta en divergencias salvo que se exijan todos los pivotes; los tres contactos de meseta deben ser extremos. Se examinan hasta 24 cierres recientes, el registro V3.1 conserva los candidatos únicos cuando está habilitado.')
    if not events:
        st.info('Sin candidatos que cumplan los filtros en este snapshot.'); return
    table=pd.DataFrame([dict(symbol=e['symbol'],mechanism=KINDS[e['kind']],confirmation=date(e['confirmed_ms']),age=e['age_bars'],price_pct=e['price_change_pct'],rsi_change=e['rsi_change'],rsi_range=e['rsi_range'],rsi_anchors=' / '.join(f'{p["rsi"]:.2f}' for p in e['anchors']),event_id=e['event_id']) for e in events])
    st.dataframe(table.drop(columns=['event_id']).round(3),hide_index=True,use_container_width=True,height=340)
    st.download_button('Descargar candidatos CSV',table.to_csv(index=False).encode(),f'rsi_exhaustion_{tf}_{period}_{snap["close_ms"]}.csv','text/csv',key='rsi_ex_csv')
    by_id={e['event_id']:e for e in events}; ids=list(by_id)
    if st.session_state.get('rsi_ex_event') not in by_id: st.session_state['rsi_ex_event']=ids[0]
    chosen=st.selectbox('Inspeccionar evento',ids,format_func=lambda k:f'{by_id[k]["symbol"]} · {KINDS[by_id[k]["kind"]]} · {date(by_id[k]["confirmed_ms"])}',key='rsi_ex_event')
    event=by_id[chosen]; st.caption(f'Confirmado {date(event["confirmed_ms"])} · Δ precio {event["price_change_pct"]:+.3f}% · Δ RSI {event["rsi_change"]:+.2f}')
    try:
        bars=closed_suffix(client.lrange(history_key(event['symbol'],tf),0,-1),event['symbol'],tf,snap['close_ms'])
    except redis.RedisError as exc:
        st.warning(f'No hay acceso al historial del inspector: {exc}'); return
    if not bars or bars[0]['timestamp']+TF_MS[tf]>min(a['price_close_ms'] for a in event['anchors']):
        st.warning('El buffer actual no contiene todos los anclajes del evento.'); return
    frame=pd.DataFrame(bars); frame['time']=pd.to_datetime(frame.timestamp+TF_MS[tf],unit='ms',utc=True); frame['rsi']=wilder(frame.close.tolist(),period)
    earliest=min(min(a['rsi_close_ms'],a['price_close_ms']) for a in event['anchors'])
    frame=frame[frame.timestamp+TF_MS[tf]>=earliest-20*TF_MS[tf]]
    fig=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.65,.35],vertical_spacing=.07)
    fig.add_trace(go.Candlestick(x=frame.time,open=frame.open,high=frame.high,low=frame.low,close=frame.close,name='Precio'),row=1,col=1)
    fig.add_trace(go.Scatter(x=frame.time,y=frame.rsi,name=f'RSI {period}',line=dict(color='#a58adb')),row=2,col=1)
    color='#f04465' if event['kind'] in ('BEARISH_DIVERGENCE','UPPER_PLATEAU') else '#16c784'
    for row,xkey,ykey in [(1,'price_close_ms','price'),(2,'rsi_close_ms','rsi')]:
        fig.add_trace(go.Scatter(x=pd.to_datetime([a[xkey] for a in event['anchors']],unit='ms',utc=True),y=[a[ykey] for a in event['anchors']],mode='lines+markers',name='Anclajes publicados',line=dict(color=color,dash='dash'),marker=dict(size=9),showlegend=row==1),row=row,col=1)
    for level in (low,50,high): fig.add_hline(y=level,line_dash='dot',row=2,col=1)
    fig.add_vline(x=pd.to_datetime(event['confirmed_ms'],unit='ms',utc=True).to_pydatetime(),line_dash='dash',line_color='#eab308')
    fig.update_yaxes(range=[0,100],row=2,col=1); fig.update_layout(template='plotly_dark',height=560,xaxis_rangeslider_visible=False,margin=dict(l=10,r=10,t=15,b=10))
    st.plotly_chart(fig,use_container_width=True,key='rsi_ex_inspector')
    st.caption('Línea amarilla: cierre de confirmación. Los anclajes son los valores publicados; el RSI de fondo se recalcula desde el buffer actual y puede variar levemente. Las velas posteriores a la confirmación son contexto visual, no participaron en detectar el evento.')
