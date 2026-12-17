"""V1.1 radar view reading enrichment and existing V1 data. No API calls."""
from pathlib import Path
import sqlite3
import time
import json

import pandas as pd
import plotly.graph_objects as go

from dashboard.views.quant_features_lux_horizontal_live_v1_view import LABELS,COLORS,fmt_time,utc
from engine.live.data.quant_features_lux_horizontal_live_v11 import groups,VERSION,HORIZONS,RULES

STATES={'CONTACTO_NUEVO':'Contacto nuevo','CONTACTO_INICIAL':'Contacto inicial (sin llegada observada)',
        'CONTACTO_PERSISTENTE':'Contacto persistente','APROXIMACION_NUEVA':'Aproximación nueva',
        'CERCA_INICIAL':'Cerca al iniciar','ACERCANDOSE':'Acercándose','ALEJANDOSE':'Alejándose',
        'CERCA_ESTABLE':'Cerca / estable','CRUCE_MUESTREADO':'Cruce entre muestras',
        'RECHAZO_MUESTREADO':'Salida por lado de llegada','SALIDA_BANDA':'Salida de banda',
        'RUPTURA_CONFIRMADA_UP':'Ruptura alcista 30m','RUPTURA_CONFIRMADA_DOWN':'Ruptura bajista 30m',
        'RETEST_CONFIRMADO':'Retest 30m','FALSA_RUPTURA_CONFIRMADA':'Retorno a banda tras ruptura',
        'ACTIVACION_V3':'Activación V3 30m','LEJOS':'Fuera de alerta'}
FRESH_STATES={'CONTACTO_NUEVO','APROXIMACION_NUEVA','CRUCE_MUESTREADO','RECHAZO_MUESTREADO','SALIDA_BANDA'}
COLS=['close_ms','open','high','low','close','volume','quote_volume']


def load(p):return json.loads(p.read_text(encoding='utf-8'))


def n(x,dec=2,suffix=''):
    return f'{x:.{dec}f}{suffix}' if x is not None else '—'


def grouped_chart(state,quote,days):
    b=pd.DataFrame(state['bars'],columns=COLS).tail(days*48)
    p=quote['price'];t=quote['quote_ms'];start=int(b.close_ms.iloc[0])
    fig=go.Figure(go.Candlestick(x=utc(b.close_ms),open=b.open,high=b.high,low=b.low,close=b.close,name='Velas cerradas 30m'))
    z=groups(state['maps'][quote['source']])
    def side(g):return 'ARRIBA' if p<g['low'] else 'ABAJO' if p>g['high'] else 'EN_BANDA'
    def distance(g):return max(g['low']-p,p-g['high'],0)/p
    for k in LABELS:
        sel=sorted([g for g in z if side(g)==k],key=lambda g:(distance(g),abs(g['center']/p-1)))[:3]
        for g in sel:
            left=max(start,g['first_seen_ms'])
            if left>t:continue
            color=COLORS[k]
            fig.add_shape(type='rect',x0=utc(left),x1=utc(t),y0=g['low'],y1=g['high'],fillcolor=color,
                          opacity=.2,line=dict(color=color,width=1),layer='below')
            fig.add_trace(go.Scatter(x=[utc(left),utc(t)],y=[g['center']]*2,mode='lines',
                          line=dict(color=color,dash='dot'),name=LABELS[k],legendgroup=k,showlegend=g is sel[0],
                          hovertemplate=f"{g['members_n']} horizontales · {g['center']:.9g}<extra></extra>"))
    fig.add_trace(go.Scatter(x=[utc(t)],y=[p],mode='markers',name='Último precio',marker=dict(color='#f6f6f6',size=10)))
    fig.update_layout(height=510,xaxis_rangeslider_visible=False,margin=dict(l=10,r=10,t=15,b=10),legend=dict(orientation='h'))
    return fig


def detail(st,rows,source):
    choices=sorted({r['symbol'] for r in rows})
    if not choices:st.info('Todavía no hay símbolos actualizados.');return
    if st.session_state.get('lux11_symbol') not in choices:st.session_state['lux11_symbol']=choices[0]
    s=st.selectbox('Moneda',choices,key='lux11_symbol')
    z=[r for r in rows if r['symbol']==s];r=z[0]
    pre=st.columns(4)
    pre[0].metric('Compresión PRE 2h',n(r['compression_2h'],2,'x'))
    pre[1].metric('Compresión PRE 4h',n(r['compression_4h'],2,'x'))
    pre[2].metric('Compresión PRE 6h',n(r['compression_6h'],2,'x'))
    pre[3].metric('Vol. última cerrada',n(r['last_volume_ratio'],2,'x'))
    st.caption('Ratio rango actual / rango anterior del mismo tamaño. ≤1 significa compresión relativa. Volumen: última vela cerrada frente a mediana de las 20 anteriores.')
    days=st.select_slider('Historial gráfico (días)',[1,2,3,5,7],value=3,key='lux11_days')
    try:
        state=load(source/'state'/(s+'.json'))
        if state['last_ms']==r['structure_ms']:st.plotly_chart(grouped_chart(state,r,days),use_container_width=True)
        else:st.info('Esperando el mapa actualizado.')
    except (ValueError,OSError,KeyError) as e:st.warning(str(e))
    for x in z:
        with st.expander(f"{LABELS[x['side']]} · {x['low']:.8g} – {x['high']:.8g} · {x['distance_pct']:.3f}%",expanded=True):
            a=st.columns(4)
            a[0].metric('Horizontales agrupados',x['members']);a[1].metric('Toques independientes',('≥' if not x['quality_complete'] and x['touches'] is not None else '')+str(x['touches']) if x['touches'] is not None else '—')
            a[2].metric('ROOM arriba',n(x['room_up'],2,'%'));a[3].metric('ROOM abajo',n(x['room_down'],2,'%'))
            st.write(f"**{STATES.get(x['state'],x['state'])}** · {x['anchors']} anclajes · Edad zona {x['age_h']:.1f}h")
            if x.get('closed_state'):st.write('Último estado cerrado de la zona: '+STATES.get(x['closed_state'],x['closed_state']))
            st.write(f"Último toque cerrado: {fmt_time(x['last_touch_ms'])} · Excursión mediana tras toque: {n(x['rejection_median_pct'],2,'%')}")
            st.caption(x['families'])
    st.write('**Condiciones PRE observables**')
    st.write(('✓' if r['compression_2h'] is not None and r['compression_2h']<=1 else '—')+' B-COMPRESSION2H: ratio 2h ≤ 1')
    st.write(('✓' if r['base_hours'] in (3,4,6) else '—')+f" B-BASE: base máxima de 3, 4 o 6h (actual: {r['base_hours'] if r['base_hours'] is not None else '—'})")
    st.caption('Compatibilidad parcial PRE, no señal B: las condiciones de la vela de ruptura sólo se conocen al cerrar.')


def events_view(st,m,folder):
    metrics=st.columns(3);metrics[0].metric('Eventos registrados',m['stats']['events']);metrics[1].metric('Seguimientos activos',m['stats']['active'])
    metrics[2].metric('Horizontes maduros',sum(x['n'] for x in m['stats']['horizons'] if x['status']=='OK_MUESTREADO'))
    if m['stats']['horizons']:
        st.dataframe(pd.DataFrame(m['stats']['horizons']).rename(columns={'h':'Horizonte (min)','status':'Cobertura','n':'Registros'}),hide_index=True,use_container_width=True)
    st.caption('Registro prospectivo desde el comienzo de V1.1. El precio de referencia es el observado por el radar; las excursiones se miden con cotizaciones muestreadas, no con máximos/mínimos exactos del mercado. No equivale a un backtest de ejecución.')
    if not m['events']:st.info('Todavía no se registraron transiciones nuevas.');return
    ev=pd.DataFrame([{'ID':e['id'],'Hora UTC':fmt_time(e['observed_ms']),'Símbolo':e['symbol'],'Mapa':e['source'],'Evento':STATES.get(e['kind'],e['kind']),'Precio observado':e['price']} for e in m['events']])
    kind=st.selectbox('Tipo de evento',['Todos']+sorted(ev.Evento.unique()),key='lux11_evkind')
    s=st.text_input('Filtrar historial por símbolo',key='lux11_evsearch').upper()
    ev=ev[(ev.Evento==kind if kind!='Todos' else True)&ev['Símbolo'].str.contains(s,regex=False)]
    st.dataframe(ev.drop(columns='ID'),hide_index=True,use_container_width=True)
    if ev.empty:return
    eid=st.selectbox('Inspeccionar evento',ev.ID.tolist(),format_func=lambda x: (ev.loc[ev.ID==x,'Símbolo'].iloc[0]+' · '+ev.loc[ev.ID==x,'Evento'].iloc[0]+' · '+ev.loc[ev.ID==x,'Hora UTC'].iloc[0]),key='lux11_event')
    e=next(x for x in m['events'] if x['id']==eid);st.json(e['payload'],expanded=False)
    try:
        with sqlite3.connect('file:'+str((folder/'events.sqlite3').resolve())+'?mode=ro',uri=True,timeout=2) as db:
            o=pd.read_sql_query('SELECT horizon_min,status,end_ms,return_pct,mfe_up_pct,mae_up_pct,samples FROM outcomes WHERE id=? ORDER BY horizon_min',db,params=(eid,))
            st.dataframe(pd.DataFrame({'horizon_min':HORIZONS}).merge(o,how='left',on='horizon_min').fillna({'status':'PENDIENTE'}),hide_index=True,use_container_width=True)
            # Event export includes all persisted events, not only recent snapshot rows.
            if st.button('Preparar CSV del registro',key='lux11_export'):
                export=pd.read_sql_query('SELECT * FROM events ORDER BY observed_ms',db)
                outcomes=pd.read_sql_query('SELECT * FROM outcomes ORDER BY id,horizon_min',db)
                st.session_state['lux11_export_events']=export.to_csv(index=False).encode('utf-8-sig')
                st.session_state['lux11_export_outcomes']=outcomes.to_csv(index=False).encode('utf-8-sig')
            if 'lux11_export_events' in st.session_state:
                st.download_button('Descargar eventos CSV',st.session_state['lux11_export_events'],'lux_live_v11_events.csv','text/csv')
                st.download_button('Descargar resultados CSV',st.session_state['lux11_export_outcomes'],'lux_live_v11_outcomes.csv','text/csv')
    except (OSError,sqlite3.Error) as e:st.warning(f'Registro no disponible: {e}')


def render(st,folder,source):
    st.subheader('Radar horizontal 30m · V1.1')
    st.caption('Zonas agrupadas sólo para inspección. Memoria V2 y reglas congeladas intactas.')
    try:m=load(folder/'snapshot.json')
    except (OSError,ValueError):
        st.info('La nueva extensión todavía no publicó datos. Dejá el worker V1 ejecutándose e iniciá V1.1.')
        st.code('python -u -m engine.live.data.quant_features_lux_horizontal_live_v11',language='bash');return
    now=time.time_ns()//1_000_000;cut=((now-5000)//1_800_000)*1_800_000
    if m.get('version')!=VERSION:st.error('Versión de snapshot incompatible.');return
    fresh=m['source_ok'] and -5000<=now-m['created_ms']<=40000 and m.get('cutoff_ms')==cut
    all_rows=[r for r in m['rows'] if fresh and -5000<=now-r['quote_ms']<=60000 and r['structure_ms']==cut]
    if not fresh:st.warning('Radar sin snapshot vigente. Se conserva el historial, pero no se muestran candidatos antiguos como actuales.')
    covered=len({r['symbol'] for r in all_rows})
    st.progress(min(1, m['covered']/max(1,m['requested'])) if fresh else 0,text=f"Cobertura del motor: {m['covered'] if fresh else 0}/{m['requested']} · símbolos con zonas: {covered}")
    st.caption(f"Snapshot {fmt_time(m['created_ms'])} · Breadth 6h: {n(m.get('breadth'),1,'%')} (sólo universo completo)")
    tabs=st.tabs(['Radar por zonas','Inspección','Activaciones V3','Eventos y seguimiento'])
    with tabs[0]:
        if fresh:
            a=st.columns(3)
            mode=a[0].selectbox('Mapa',m.get('modes',['V2']),key='lux11_map')
            threshold=a[1].slider('Distancia máxima (%)',.1,3.,.5,.1,key='lux11_distance')
            side=a[2].selectbox('Ubicación',['Todos','ARRIBA','ABAJO','EN_BANDA'],format_func=lambda k:LABELS.get(k,k),key='lux11_side')
            rows=[r for r in all_rows if r['source']==mode and r['distance_pct']<=threshold]
            mm=st.columns(4)
            mm[0].metric('Contactos nuevos',len({r['symbol'] for r in rows if r['state']=='CONTACTO_NUEVO'}))
            mm[1].metric('En contacto',len({r['symbol'] for r in rows if r['side']=='EN_BANDA'}))
            mm[2].metric('Acercándose',len({r['symbol'] for r in rows if r['state'] in ('ACERCANDOSE','APROXIMACION_NUEVA')}))
            mm[3].metric('PRE compresión ≤1',len({r['symbol'] for r in rows if r['compression_2h'] is not None and r['compression_2h']<=1}))
            a=st.columns(4)
            search=a[0].text_input('Buscar símbolo',key='lux11_search').strip().upper()
            new=a[1].checkbox('Sólo transiciones recientes',key='lux11_new')
            comp=a[2].checkbox('Sólo PRE 2h ≤ 1',key='lux11_comp')
            sort=a[3].selectbox('Orden',['Llegadas nuevas','Distancia','Anclajes','Toques','ROOM'],key='lux11_sort')
            rows=[r for r in rows if search in r['symbol'] and (side=='Todos' or side==r['side']) and (not new or r['state'] in FRESH_STATES) and (not comp or (r['compression_2h'] is not None and r['compression_2h']<=1))]
            def sortkey(r):
                if sort=='Anclajes':return (-r['anchors'],r['distance_pct'])
                if sort=='Toques':return (-(r['touches'] if r['touches'] is not None else -1),r['distance_pct'])
                if sort=='ROOM':return (-max(r['room_up'] or 0,r['room_down'] or 0),r['distance_pct'])
                if sort=='Distancia':return (r['distance_pct'],r['symbol'])
                return (0 if r['state']=='CONTACTO_NUEVO' else 1 if r['state'] in FRESH_STATES else 2,r['distance_pct'])
            rows.sort(key=sortkey)
            if rows:
                table=pd.DataFrame([{'Símbolo':r['symbol'],'Estado':STATES.get(r['state'],r['state']),'Zona':LABELS[r['side']],
                       'Dist. %':round(r['distance_pct'],4),'Cercanía':100*max(0,1-r['distance_pct']/threshold),
                       'Niveles':r['members'],'Familias':len(r['families'].split(' | ')),'Anclajes':r['anchors'],'Toques':r['touches'],'Historia': 'Completa' if r['quality_complete'] else 'Parcial',
                       'Edad h':round(r['age_h'],1),'ROOM ↑ %':r['room_up'],'ROOM ↓ %':r['room_down'],
                       'Comp. 2h':r['compression_2h'],'Vol. cerrada x':r['last_volume_ratio']} for r in rows])
                st.dataframe(table,hide_index=True,use_container_width=True,column_config={'Cercanía':st.column_config.ProgressColumn('Cercanía',min_value=0,max_value=100,format='%.0f%%')})
            else:st.info('No hay coincidencias con los filtros.')
            st.caption('Se muestra la zona más cercana de cada lado y en contacto. Los contadores son símbolos únicos por categoría y pueden solaparse. El registro guarda transiciones de todas las zonas vigiladas.')
        else:mode='V2'
    with tabs[1]:detail(st,[r for r in all_rows if r['source']==mode],source)
    with tabs[2]:
        st.caption('Activaciones V3 reconstruidas con el mapa V2 anterior al cierre y el foco original más alto cruzado. Predicados brutos, sin cooldown ni cartera. Los símbolos del piloto se identifican. La ausencia de datos se marca como desconocida.')
        activations=m.get('activations',[]) if fresh else []
        if activations:
            for a in activations:
                st.write(f"**{a['symbol']}** · {fmt_time(a['signal_ms'])} · foco {a['focus']:.9g} · {'UNSEEN' if a['unseen'] else 'PILOTO'}")
                st.write('Compatibles: '+', '.join(k for k,v in a['raw_rules'].items() if v is True))
                unk=[k for k,v in a['raw_rules'].items() if v is None]
                if unk:st.caption('Desconocidas: '+', '.join(unk))
                with st.expander('PRE y reglas completas'):st.json(a,expanded=False)
        else:st.info('No hay activaciones observadas en el último cierre. Se requiere disponer del mapa previo; no se inventan las que pudieron ocurrir durante una desconexión.')
    with tabs[3]:events_view(st,m,folder)


def render_lux_live_v11(st,root):
    base=Path(root).parent
    folder=base/'lux_horizontal_live_v11';source=base/'lux_horizontal_live_v1'
    if hasattr(st,'fragment'):
        @st.fragment(run_every=10)
        def fragment():render(st,folder,source)
        fragment()
    else:
        st.button('Actualizar',key='lux11_refresh')
        render(st,folder,source)
