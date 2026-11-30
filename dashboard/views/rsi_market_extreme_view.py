"""On-demand V3.5 historical extreme reaction research. No Redis writes."""
import os
import sqlite3
from datetime import datetime, timezone, timedelta
import pandas as pd
import streamlit as st
from engine.live.data.rsi_market_core import PERIODS
from engine.live.data.rsi_market_replay import open_archive, catalog, DEFAULT_ARCHIVE
from engine.live.data.rsi_market_extreme import (STEP, HORIZONS, TARGETS, load, episodes, describe,
    statistics, threshold_grid, simulate)
from dashboard.views.rsi_market_extreme_chart import chart

STATE='rsi_extreme_v35_result'

def dt(ms): return datetime.fromtimestamp(ms/1000,timezone.utc)
def fmt(ms): return dt(ms).strftime('%d/%m %H:%M UTC')
def midnight(day): return int(datetime.combine(day,datetime.min.time(),tzinfo=timezone.utc).timestamp()*1000)
def frame(rows):
    f=pd.DataFrame(rows)
    for col in ('close_ms','entry_ms','exit_ms'):
        if col in f: f[col.replace('_ms','_utc')]=pd.to_datetime(f[col],unit='ms',utc=True)
    return f

def show_table(rows):
    st.dataframe(frame(rows).round(4),hide_index=True,use_container_width=True)



def render_extreme():
    st.markdown('### RSI Extreme Reaction V3.5')
    st.caption('1m · Archivo histórico V1 · UTC · Investigación independiente · Solo lectura. Máximo 7 días y 20.000 episodios por consulta.')
    st.info('Se analizan revisiones finales de snapshots. No hay OHLC histórico en esta fuente: precio, excursiones y TP/SL se miden únicamente en cierres archivados, sin simular mechas ni fills reales.')
    path=os.getenv('RSI_MARKET_ARCHIVE',str(DEFAULT_ARCHIVE))
    try:
        with open_archive(path) as conn: info=catalog(conn).get('1m')
        if not info: st.warning('No hay snapshots 1m.'); return
        st.caption(f'{info["count"]:,} snapshots disponibles · {fmt(info["first"])} a {fmt(info["last"])}')
        first,last=dt(info['first']).date(),dt(info['last']).date()
        with st.form('rsi_extreme_v35_query'):
            a,b,c=st.columns(3)
            period=a.selectbox('Período RSI',PERIODS,index=0)
            high=b.number_input('Sobrecompra ≥',min_value=51.,max_value=100.,value=95.,step=1.)
            low=c.number_input('Sobreventa ≤',min_value=0.,max_value=49.,value=3.,step=1.)
            a,b,c=st.columns(3)
            start_day=a.date_input('Desde (UTC)',value=max(first,last-timedelta(days=6)),min_value=first,max_value=last)
            end_day=b.date_input('Hasta (UTC, inclusive)',value=last,min_value=first,max_value=last)
            symbol=c.text_input('Símbolo exacto (vacío = todos)').strip().upper()
            a,b=st.columns(2)
            horizon=a.selectbox('Horizonte para comparar umbrales (min)',HORIZONS,index=3)
            target=b.selectbox('Reacción favorable objetivo (%)',TARGETS,index=2)
            run=st.form_submit_button('Buscar episodios y analizar',type='primary')
        if run:
            st.session_state.pop(STATE,None)
            start=max(info['first'],midnight(start_day)); end=min(info['last'],midnight(end_day+timedelta(days=1))-STEP)
            with st.spinner('Leyendo snapshots y agrupando episodios extremos...'):
                with open_archive(path) as conn: data=load(conn,start,end,period,symbol)
                shorts,unknown_short=episodes(data,'SHORT',high); longs,unknown_long=episodes(data,'LONG',low)
                ev=sorted(shorts+longs,key=lambda x:(x['close_ms'],x['symbol'],x['side']))
                rows=describe(data,ev)
                grid=threshold_grid(data,horizon,target,low,high)
                st.session_state[STATE]=dict(data=data,rows=rows,grid=grid,high=high,low=low,horizon=horizon,target=target,
                                             symbol=symbol,unknown_short=unknown_short,unknown_long=unknown_long)
        if STATE not in st.session_state:
            st.caption('Elegí el rango y ejecutá la búsqueda. No hay procesamiento continuo.'); return
        if st.button('Liberar resultados de la sesión',key='rsi35_clear'):
            st.session_state.pop(STATE,None); return
        results(st.session_state[STATE])
    except (sqlite3.Error,OSError,ValueError,KeyError,TypeError,EOFError) as exc:
        st.error(f'No se pudo completar la consulta: {exc}')


def results(result):
    data,rows=result['data'],result['rows']; hi,lo=result['high'],result['low']; h,target=result['horizon'],result['target']
    st.caption(f'Resultado congelado de la última búsqueda · {fmt(data.start)} — {fmt(data.end)} · RSI {data.period} · ≥ {hi:g} / ≤ {lo:g} · {result["symbol"] or "Todos los activos"}')
    a,b,c,d=st.columns(4)
    a.metric('Cierres archivados',f'{data.snapshots:,}/{(data.end-data.start)//STEP+1:,}')
    b.metric('Símbolos en consulta',len(data.series))
    c.metric('Episodios SHORT',sum(r['side']=='SHORT' for r in rows))
    d.metric('Episodios LONG',sum(r['side']=='LONG' for r in rows))
    st.caption(f'Cobertura global del archivo (antes de filtro de símbolo): {data.valid_rows:,}/{data.expected_rows:,} filas con RSI y precio válidos. Inicios extremos inciertos excluidos: SHORT {result["unknown_short"]}, LONG {result["unknown_long"]}. Un extremo sostenido cuenta una sola vez. Un hueco nunca se rellena.')
    st.markdown('#### Reacciones desde el cierre del extremo')
    st.caption(f'Objetivo: {target:g}% en dirección favorable. MFE/MAE de cierres, no intravela. Se excluyen del denominador los horizontes sin recorrido completo. MAE se muestra como magnitud positiva.')
    stats=[]
    for side in ('SHORT','LONG'):
        subset=[r for r in rows if r['side']==side]
        for horizon in HORIZONS: stats.append(dict(side=side,horizon_min=horizon,**statistics(subset,horizon,target)))
    show_table(stats)
    st.markdown('#### Comparación de umbrales')
    st.caption(f'{h} minutos · objetivo {target:g}% · Cada umbral define sus propios episodios; no son muestras independientes.')
    show_table(result['grid'])
    st.markdown('#### Probabilidad de alcanzar distintos objetivos')
    show_table([dict(side=side,target_pct=t,**{f'hit_pct_{horizon}m':statistics([r for r in rows if r['side']==side],horizon,t)['hit_pct'] for horizon in HORIZONS}) for side in ('SHORT','LONG') for t in TARGETS])
    st.download_button('Exportar estadísticas CSV',pd.DataFrame(stats).to_csv(index=False).encode(),'rsi_extreme_stats.csv','text/csv')
    st.download_button('Exportar comparación de umbrales CSV',pd.DataFrame(result['grid']).to_csv(index=False).encode(),'rsi_extreme_thresholds.csv','text/csv')
    if not rows: st.info('No hay inicios de episodios confirmables para los umbrales elegidos.'); return
    st.markdown('#### Episodios e inspector')
    direction=st.selectbox('Dirección a mostrar',['Ambas','SHORT','LONG'],key='rsi35_inspector_side')
    query=st.text_input('Filtrar símbolo en resultados',key='rsi35_inspector_symbol').strip().upper()
    filtered=[r for r in rows if (direction=='Ambas' or r['side']==direction) and query in r['symbol']]
    st.download_button('Exportar episodios filtrados CSV',frame(filtered).to_csv(index=False).encode(),'rsi_extreme_events.csv','text/csv')
    if filtered:
        pages=(len(filtered)+99)//100
        page=st.number_input('Página de episodios (100 por página)',1,pages,1,key=f'rsi35_page_{pages}')
        part=filtered[(page-1)*100:page*100]; f=frame(part)
        cols=['symbol','side','close_utc','rsi','price','available_post']+[f'return_{x}' for x in HORIZONS]
        st.dataframe(f[cols].round(5),hide_index=True,use_container_width=True)
        options={r['event_id']:r for r in part}
        event_id=st.selectbox('Seleccionar episodio',list(options),format_func=lambda k:f'{options[k]["symbol"]} · {fmt(options[k]["close_ms"])} · {options[k]["side"]} · RSI {options[k]["rsi"]:.2f}')
        event=options[event_id]
        a,b,c=st.columns(3); pre=a.selectbox('Velas PRE',[15,30,60],index=1); post=b.selectbox('Velas POST',[1,2,3,5,10,15,30],index=6); visible=c.checkbox('Mostrar POST del gráfico',value=True)
        st.plotly_chart(chart(data,event,pre,post if visible else 0,lo,hi),use_container_width=True)
        st.caption('El marcador amarillo indica el primer cierre extremo. La línea de precio representa cierres; no son velas OHLC. Los huecos quedan visibles.')
        if visible: show_table([dict(horizon_min=x,return_pct=event[f'return_{x}'],mfe_close=event[f'mfe_close_{x}'],mae_close=event[f'mae_close_{x}']) for x in HORIZONS if x<=post])
    else: st.info('Sin coincidencias para este filtro de inspector.')
    st.markdown('#### Simulación retrospectiva · 1 slot · sin apalancamiento')
    st.warning('Entrada aproximada al siguiente cierre si la revisión archivada se generó antes de ese cierre. TP/SL se evalúan al cierre, con salida al precio observado. No equivale a ejecución real. Un hueco durante una operación detiene la simulación; no se omite retrospectivamente.')
    a,b,c=st.columns(3); tp=a.number_input('TP (%)',.05,5.,.3,.05); sl=b.number_input('SL (%)',.05,5.,.5,.05); cost=c.number_input('Coste total ida/vuelta (%)',0.,2.,.12,.01)
    a,b,c=st.columns(3); hold=a.selectbox('Máximo tiempo en posición (min)',HORIZONS,index=3); initial=b.number_input('Capital inicial (USDT)',1.,1e7,1000.,100.); side=c.selectbox('Dirección de simulación',['Ambas','SHORT','LONG'])
    sim=simulate(data,[r for r in rows if side=='Ambas' or side==r['side']],hold,tp,sl,cost,initial)
    a,b,c,d=st.columns(4); a.metric('Capital realizado',f'{sim["equity"]:,.2f}'); b.metric('Retorno realizado',f'{sim["net_pct"]:.2f}%'); c.metric('Operaciones cerradas',len(sim['trades'])); d.metric('Drawdown realizado',f'{sim["max_realized_dd_pct"]:.2f}%')
    st.caption(f'Ganadoras netas: {sim["wins"]} · Omitidas por slot ocupado: {sim["skipped_busy"]} · Entradas no evaluables: {sim["missed_entry"]} · No evaluadas tras parada: {sim["not_evaluated"]}. Empates: orden alfabético de símbolo; no se optimiza por resultado.')
    if sim['unresolved']: st.warning(f'Simulación detenida con posición sin salida verificable: {sim["unresolved"]["symbol"]} · {fmt(sim["unresolved"]["entry_ms"])}. El capital realizado no incluye su resultado.')
    if sim['trades']:
        f=frame(sim['trades']); st.line_chart(f.set_index('exit_utc')['equity']); st.dataframe(f[['symbol','side','entry_utc','exit_utc','reason','gross_pct','net_pct','equity']].round(4),hide_index=True,use_container_width=True)
        st.download_button('Exportar operaciones CSV',f.to_csv(index=False).encode(),'rsi_extreme_trades.csv','text/csv')
