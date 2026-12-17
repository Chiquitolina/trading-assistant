"""Read-only Streamlit radar; all discovery/network work stays in the worker."""
import json
from pathlib import Path
import time

import pandas as pd
import plotly.graph_objects as go

LABELS = {'ARRIBA':'Resistencia potencial','ABAJO':'Soporte potencial','EN_BANDA':'En contacto'}
COLORS = {'ARRIBA':'#ff9f66','ABAJO':'#43c6a3','EN_BANDA':'#edc55b'}
MOVEMENT = {'ACERCÁNDOSE':'↗ Acercándose','ALEJÁNDOSE':'↘ Alejándose','ESTABLE':'→ Estable',
            'EN_BANDA':'● En banda','CAMBIO_DE_LADO':'⇄ Cambio de lado','SIN_HISTORIA':'Sin historia'}
COLS = ['close_ms','open','high','low','close','volume','quote_volume']
VERSION = 'UQ_LUX_HORIZONTAL_LIVE_V1'


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def utc(t):
    return pd.to_datetime(t,unit='ms',utc=True)


def fmt_time(t):
    return utc(t).strftime('%d/%m %H:%M:%S UTC') if t is not None else '—'


def chart(state, quote, days):
    b=pd.DataFrame(state['bars'],columns=COLS).tail(days*48)
    t=quote['quote_ms']
    p=quote['price']
    start=int(b.close_ms.iloc[0])
    fig=go.Figure(go.Candlestick(x=utc(b.close_ms),open=b.open,high=b.high,low=b.low,close=b.close,name='Velas cerradas 30m'))
    mode=quote['source']
    levels=state['maps'][mode]
    # Display a few closest levels on either side, plus actual contact(s).
    def side(z):
        return 'ARRIBA' if p<z['low'] else 'ABAJO' if p>z['high'] else 'EN_BANDA'
    def dist(z):
        return max(z['low']-p,p-z['high'],0)/p
    for k in LABELS:
        sel=sorted([z for z in levels if side(z)==k],key=lambda z:(dist(z),abs(z['center']/p-1)))[:3]
        for z in sel:
            left=max(start,z['first_seen_ms'])
            if left>t:continue
            color=COLORS[k]
            fig.add_shape(type='rect',x0=utc(left),x1=utc(t),y0=z['low'],y1=z['high'],
                          fillcolor=color,opacity=.14,line=dict(color=color,width=1),layer='below')
            fig.add_trace(go.Scatter(x=[utc(left),utc(t)],y=[z['center']]*2,mode='lines',
                          line=dict(color=color,width=1.4,dash='dot'),name=LABELS[k],
                          legendgroup=k,showlegend=z is sel[0],
                          hovertemplate=f"{z['center']:.9g} · {' | '.join(z['families'])}<extra></extra>"))
    fig.add_trace(go.Scatter(x=[utc(t)],y=[p],mode='markers',marker=dict(size=10,color='#f7f7fa'),
                            name='Último precio',hovertemplate='%{y:.9g}<extra></extra>'))
    fig.update_layout(height=510,xaxis_rangeslider_visible=False,margin=dict(l=10,r=10,t=20,b=10),
                      legend=dict(orientation='h'),hovermode='closest')
    return fig


def _render(st,folder):
    path=folder/'snapshot.json'
    st.subheader('Radar horizontal 30m · en vivo')
    st.caption('Memoria LUX V2 confirmada. Cercanía a bandas horizontales, sin filtro PRE, compresión, volumen ni señal de entrada.')
    if not path.exists():
        st.info('El radar todavía no tiene un snapshot. Iniciá el worker en el VPS.')
        st.code('python -u -m engine.live.data.quant_features_lux_horizontal_live_v1',language='bash')
        return
    try:
        m=load(path)
        if m['version']!=VERSION:raise ValueError('Versión incompatible')
    except (OSError,ValueError,KeyError) as e:
        st.error(f'No se pudo leer el radar: {e}')
        return
    now=time.time_ns()//1_000_000
    delay=(now-m['created_ms'])/1000
    if delay>max(40,3*m['poll_seconds']) or delay< -5:
        st.warning(f'RADAR DESCONECTADO · último snapshot {fmt_time(m["created_ms"])}. No se muestran candidatos viejos como actuales.')
        return
    if m.get('ticker_error'):
        st.warning('Cotizaciones no disponibles · '+m['ticker_error'])
    cut=((now-5000)//1_800_000)*1_800_000
    rows=[r for r in m['rows'] if -5000<=now-r['quote_ms']<=60_000 and r['structure_ms']==cut]
    valid={s['symbol'] for s in m['statuses'] if s['status']=='OK' and s['last_ms']==cut
           and s['quote_ms'] is not None and -5000<=now-s['quote_ms']<=60_000}
    st.caption(f'Snapshot {fmt_time(m["created_ms"])} · último cierre exigido {fmt_time(cut)} · actualización cada {m["poll_seconds"]} s')
    st.progress(len(valid)/max(1,m['requested']),text=f'Cobertura utilizable: {len(valid)} / {m["requested"]} símbolos')
    if len(valid)<m['requested']:
        st.caption('Los símbolos sin velas cerradas al día o sin cotización fresca quedan fuera del ranking.')
    controls=st.columns([1.2,1,1.2])
    threshold=controls[0].slider('Distancia máxima a banda (%)',0.1,3.0,.5,.1,key='lux_live_dist')
    source=controls[1].selectbox('Mapa',m['modes'],key='lux_live_source')
    side=controls[2].selectbox('Ubicación del nivel',['Todos','ARRIBA','ABAJO','EN_BANDA'],format_func=lambda x:LABELS.get(x,x),key='lux_live_side')
    only=st.checkbox('Sólo acercándose (o ya en contacto)',False,key='lux_live_approaching')
    search=st.text_input('Buscar símbolo',key='lux_live_query',placeholder='BTCUSDT, ETHUSDT…').strip().upper()
    base=[r for r in rows if r['source']==source]
    near=[r for r in base if r['distance_pct']<=threshold]
    metrics=st.columns(4)
    metrics[0].metric('En contacto',len({r['symbol'] for r in near if r['side']=='EN_BANDA'}))
    metrics[1].metric('Cerca de resistencia',len({r['symbol'] for r in near if r['side']=='ARRIBA'}))
    metrics[2].metric('Cerca de soporte',len({r['symbol'] for r in near if r['side']=='ABAJO'}))
    metrics[3].metric('Acercándose',len({r['symbol'] for r in near if r['movement']=='ACERCÁNDOSE'}))
    visible=[r for r in near if (side=='Todos' or r['side']==side)
             and (not only or r['movement'] in ('ACERCÁNDOSE','EN_BANDA')) and search in r['symbol']]
    visible.sort(key=lambda r:(r['distance_pct'],r['symbol'],r['side']))
    st.caption('Distancia al borde más cercano de la banda. Movimiento: cambio de distancia a la misma banda en los últimos 30–90 s; no es una predicción.')
    if visible:
        table=pd.DataFrame([{'Símbolo':r['symbol'],'Nivel':LABELS[r['side']], 'Dist. (%)':round(r['distance_pct'],4),
                             'Cercanía':max(0,100*(1-r['distance_pct']/threshold)),
                             'Movimiento':MOVEMENT[r['movement']], 'Precio':f"{r['price']:.10g}",
                             'Horizontal':f"{r['center']:.10g}",'Anclajes':r['anchors'],
                             'Edad (h)':round((r['structure_ms']-r['first_seen_ms'])/3600000,1),
                             'Familias':r['families']} for r in visible])
        if hasattr(st,'column_config'):
            st.dataframe(table,use_container_width=True,hide_index=True,column_config={
                'Cercanía':st.column_config.ProgressColumn('Cercanía',min_value=0,max_value=100,format='%.0f%%')})
        else:
            st.dataframe(table,use_container_width=True)
    else:
        st.info('No hay símbolos que cumplan los filtros en las cotizaciones frescas.')
    st.subheader('Inspección de moneda')
    # All currently valid quotes are selectable, even when outside the alert threshold.
    by_symbol={}
    for r in base:
        by_symbol.setdefault(r['symbol'],r)
    choices=sorted(by_symbol)
    if choices:
        choice=st.selectbox('Moneda',choices,key='lux_live_chart_symbol')
        days=st.select_slider('Historial gráfico (días)',[1,2,3,5,7],value=3,key='lux_live_chart_days')
        r=by_symbol[choice]
        try:
            state=load(folder/'state'/(choice+'.json'))
            if state['last_ms']!=r['structure_ms']:
                st.info('El mapa se está actualizando; esperá el siguiente snapshot.')
            else:
                st.plotly_chart(chart(state,r,days),use_container_width=True)
                z=[q for q in base if q['symbol']==choice]
                for q in z:
                    st.write(f"**{LABELS[q['side']]}** · {q['center']:.9g} · {q['distance_pct']:.3f}% · {MOVEMENT[q['movement']]} · {q['families']}")
        except (OSError,ValueError,KeyError) as e:
            st.warning(f'Gráfico aún no disponible: {e}')
    with st.expander('Auditoría de cobertura'):
        a=pd.DataFrame(m['statuses'])
        a['last_ms']=a['last_ms'].map(lambda x:fmt_time(int(x)) if pd.notna(x) else '—')
        a['quote_ms']=a['quote_ms'].map(lambda x:fmt_time(int(x)) if pd.notna(x) else '—')
        st.dataframe(a,use_container_width=True)
        st.caption('Las bandas están vigentes después de confirmarse; el color se asigna por su ubicación respecto del precio actual. Los niveles SHORT V1, si están habilitados, se mantienen separados.')


def render_lux_live(st,root):
    folder=Path(root).parent/'lux_horizontal_live_v1'
    # Matches existing V34B root convention. No network requests from the dashboard.
    if hasattr(st,'fragment'):
        @st.fragment(run_every=10)
        def live_fragment():
            _render(st,folder)
        live_fragment()
    else:
        st.button('Actualizar radar',key='lux_live_reload')
        _render(st,folder)
        st.caption('Esta versión de Streamlit requiere actualizar manualmente.')
