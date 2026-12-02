"""V3 live scanner UI, reading only the worker's completed snapshots."""
import json
import time
import sqlite3
from datetime import datetime, timezone

import pandas as pd
import redis
import streamlit as st

from engine.live.data.redis_market_data_protocol import STATUS_KEY, HEARTBEAT_KEY, REPLAY_CLOCK_KEY, history_key
from engine.live.data.rsi_market_core import PERIODS, PREFIX, TF_MS, boundary, closed_suffix, wilder
from engine.live.data.rsi_market_exhaustion import exhaustion_key, matches, RECENT, RADIUS, MIN_SEP, MAX_SPAN, MIN_PRICE_PCT, MIN_RSI_DIFF, PLATEAU_TOL

from engine.live.data.rsi_market_geometry_v352 import LABELS, PROFILES, classify, geometry_of, matches_profile, priority, flat_metrics

KINDS = {'BEARISH_DIVERGENCE':'Divergencia bajista','BULLISH_DIVERGENCE':'Divergencia alcista',
         'UPPER_PLATEAU':'Meseta superior','LOWER_PLATEAU':'Meseta inferior'}


def date(ms):
    return datetime.fromtimestamp(ms/1000,timezone.utc).strftime('%d/%m %H:%M UTC')


def fresh(snap, tf, source, now):
    return bool(snap and snap.get('version')==3 and snap.get('tf')==tf and snap.get('source_id')==source and snap.get('close_ms')==boundary(now,tf))


@st.fragment(run_every=5)
def render_exhaustion(host='127.0.0.1',port=6379,db=0):
    mode=st.radio('Detector en vivo',['Exhaustion G1 (original)','Pump Divergence P02 (experimental)'],horizontal=True,key='rsi_ex_live_detector')
    if mode.startswith('Pump'):
        from dashboard.views.rsi_pump_p02_live_view import render_p02
        render_p02(host,port,db)
        return
    st.markdown('## RSI Exhaustion Scanner · V3.5.2-G1')
    st.caption('Candidatos estructurales confirmados al cierre · No son entradas ni señales de rentabilidad validada.')
    c1,c2,c3,c4=st.columns(4)
    tf=c1.selectbox('Timeframe',list(TF_MS),key='rsi_ex_tf')
    period=c2.selectbox('RSI',PERIODS,key='rsi_ex_period')
    low=c3.number_input('Sobreventa',min_value=1,max_value=39,value=15 if period==6 else 30,key=f'rsi_ex_low_{period}')
    high=c4.number_input('Sobrecompra',min_value=61,max_value=99,value=85 if period==6 else 70,key=f'rsi_ex_high_{period}')
    a,b,c=st.columns([2,1,1]); lookback=a.slider('Últimos cierres (confirmación)',1,RECENT,12,key='rsi_ex_recent'); query=b.text_input('Símbolo',key='rsi_ex_symbol').strip().upper(); all_extreme=c.checkbox('Todos los pivotes extremos',key='rsi_ex_all',help='Para divergencias: por defecto solo el primer pivote debe ser extremo. Las mesetas siempre requieren los tres.')
    kinds=st.multiselect('Mecanismo',list(KINDS),default=list(KINDS),format_func=KINDS.get,key='rsi_ex_kinds')
    profile=st.selectbox('Perfil estructural experimental',list(PROFILES),format_func=PROFILES.get,key='rsi_ex_geometry_profile',help='Los filtros no alteran el registro V3. Los umbrales son hipótesis PRE, no un score de rentabilidad.')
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
    base=events
    counts={f:sum(geometry_of(e)['family']==f for e in base) for f in LABELS}
    events=sorted((e for e in base if matches_profile(e,profile)),key=priority)
    st.caption(' · '.join(f'{LABELS[f]}: {n}' for f,n in counts.items())+f' · visibles {len(events)}/{len(base)}')
    if counts['UNKNOWN']: st.info('Eventos sin geometría G1 o PRE insuficiente: no se consideran débiles ni se priorizan como fuertes.')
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
    table=pd.DataFrame([dict(symbol=e['symbol'],mechanism=KINDS[e['kind']],confirmation=date(e['confirmed_ms']),age=e['age_bars'],price_pct=e['price_change_pct'],rsi_change=e['rsi_change'],rsi_range=e['rsi_range'],rsi_anchors=' / '.join(f'{p["rsi"]:.2f}' for p in e['anchors']),event_id=e['event_id'],**flat_metrics(geometry_of(e))) for e in events])
    st.dataframe(table.drop(columns=['event_id']).round(3),hide_index=True,width='stretch',height=340)
    st.download_button('Descargar candidatos CSV',table.to_csv(index=False).encode(),f'rsi_exhaustion_{tf}_{period}_{snap["close_ms"]}.csv','text/csv',key='rsi_ex_csv')
    by_id={e['event_id']:e for e in events}; ids=list(by_id)
    if st.session_state.get('rsi_ex_event') not in by_id: st.session_state['rsi_ex_event']=ids[0]
    chosen=st.selectbox('Inspeccionar evento',ids,format_func=lambda k:f'{by_id[k]["symbol"]} · {KINDS[by_id[k]["kind"]]} · {LABELS[geometry_of(by_id[k])["family"]]} · {date(by_id[k]["confirmed_ms"])}',key='rsi_ex_event')
    event=by_id[chosen]; st.caption(f'Confirmado {date(event["confirmed_ms"])} · Δ precio {event["price_change_pct"]:+.3f}% · Δ RSI {event["rsi_change"]:+.2f}')
    try:
        bars=closed_suffix(client.lrange(history_key(event['symbol'],tf),0,-1),event['symbol'],tf,snap['close_ms'])
    except redis.RedisError as exc:
        st.warning(f'No hay acceso al historial en vivo del inspector: {exc}'); bars=[]
    from engine.live.data.rsi_market_registry import open_registry, get_event, registry_path
    from dashboard.views.rsi_market_quality_view import render_quality
    archived=None
    try:
        if registry_path().exists():
            with open_registry() as conn: archived=get_event(conn,event['event_id'])
    except (sqlite3.Error,OSError,ValueError) as exc:
        st.warning(f'No se pudo leer evidencia archivada: {exc}')
    step=TF_MS[tf]
    post=[b for b in bars if b['timestamp']+step>event['confirmed_ms']]
    live_geometry=geometry_of(event)
    if archived:
        if archived['event']['anchors']!=event['anchors']:
            st.warning('Los anclajes en vivo difieren de la primera observación; se muestra la evidencia original archivada.')
        event=archived['event']; evidence=archived['evidence']; exact=True
    else:
        if not bars or bars[0]['timestamp']+step>min(min(a['price_close_ms'],a['rsi_close_ms']) for a in event['anchors']):
            st.warning('El buffer actual no contiene todos los anclajes del evento.'); return
        evidence=[dict(b,rsi=r) for b,r in zip(bars,wilder([b['close'] for b in bars],period))]; exact=False
    if archived and classify(event,evidence) != live_geometry and live_geometry['family']!='UNKNOWN':
        st.caption('La clasificación de la lista corresponde al snapshot actual; el inspector usa el PRE original del registro. Pueden diferir si hubo correcciones.')
    show_post=st.checkbox('Mostrar POST del evento en vivo',False,key=f'rsi_ex_quality_show_{chosen}')
    origin='PENDING'
    if show_post and archived and post:
        from engine.live.data.rsi_market_post_rsi import live_rsi_from_archive
        try:
            with open_registry() as conn: origin,continued=live_rsi_from_archive(conn,event,evidence,post)
            post=continued+post[len(continued):]
        except (sqlite3.Error,OSError,ValueError,KeyError) as exc:
            st.warning(f'No se pudo continuar el RSI POST desde la evidencia: {exc}')
    try:
        render_quality(event,evidence,low,high,post=post if show_post else (),key='rsi_live_quality',exact=exact,post_origin=origin)
    except (ValueError,KeyError) as exc:
        st.warning(f'Evidencia no evaluable: {exc}')
