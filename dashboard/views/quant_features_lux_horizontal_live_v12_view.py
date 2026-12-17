"""LUX horizontal + Binance USD-M executed trade bubbles."""
import json
from pathlib import Path
import sqlite3
import time

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from engine.live.data import quant_features_lux_horizontal_live_v12 as v
from engine.live.data import quant_features_lux_horizontal_live_v12_query as q
from engine.live.data.quant_features_lux_horizontal_live_v11 import groups
from dashboard.views.quant_features_lux_horizontal_live_v1_view import LABELS, COLORS, fmt_time, utc

BUY='#31ca99';SELL='#ef6876';COLS=['close_ms','open','high','low','close','volume','quote_volume']


def short(x):
    if x is None:return '—'
    a=abs(x)
    return f'{x/1e6:,.2f}M' if a>=1e6 else f'{x/1e3:,.1f}k' if a>=1e3 else f'{x:,.1f}'


def num(x,d=2):
    return '—' if x is None else f'{x:.{d}f}'


def fig_flow(par,minute,bub,segments,start,end,tf,side,selected_event,show_zones=True,event_zone=None):
    fig=make_subplots(rows=3,cols=1,shared_xaxes=True,vertical_spacing=.035,row_heights=[.70,.15,.15])
    current=None
    if tf=='30m cerradas' and par:
        b=pd.DataFrame(par['bars'],columns=COLS)
        b=b[b.close_ms.between(start-30*v.MIN,end)]
        if len(b):
            fig.add_trace(go.Candlestick(x=utc(b.close_ms-15*v.MIN),open=b.open,high=b.high,low=b.low,close=b.close,
                              name='Binance 30m cerradas',increasing_line_color='#36b69a',decreasing_line_color='#e66b70'),row=1,col=1)
    elif tf=='1m observadas' and len(minute):
        z=minute[minute.complete.astype(bool)]
        if len(z):
            fig.add_trace(go.Candlestick(x=utc(z.minute_ms+30_000),open=z.open,high=z.high,low=z.low,close=z.close,
                              name='1m observadas · continuidad',increasing_line_color='#36b69a',decreasing_line_color='#e66b70'),row=1,col=1)
        partial=minute[~minute.complete.astype(bool)]
        if len(partial):
            fig.add_trace(go.Scatter(x=utc(partial.last_ms),y=partial.close,mode='markers',name='Minuto parcial',
                           marker=dict(color='#a4a5b4',size=4,symbol='x')),row=1,col=1)
    if len(minute):current=float(minute.iloc[-1]['close'])
    if current is None and par and par['bars']:current=float(par['bars'][-1][4])
    if par and current and show_zones:
        # Current grouped V2 map, not historical reconstruction. No drawing before discovery.
        def location(g):return 'ARRIBA' if current<g['low'] else 'ABAJO' if current>g['high'] else 'EN_BANDA'
        zg=groups(par['maps'].get('V2',[]))
        for tag in ('ARRIBA','ABAJO','EN_BANDA'):
            z=sorted([g for g in zg if location(g)==tag],key=lambda g:(max(g['low']-current,current-g['high'],0),abs(g['center']-current)))[:3]
            for g in z:
                left=max(start,g['first_seen_ms'])
                if left>=end:continue
                color=COLORS[tag]
                fig.add_shape(type='rect',x0=utc(left),x1=utc(end),y0=g['low'],y1=g['high'],fillcolor=color,opacity=.14,
                              line=dict(color=color,width=1),layer='below',row=1,col=1)
                fig.add_trace(go.Scatter(x=[utc(left),utc(end)],y=[g['center']]*2,mode='lines',name=LABELS[tag],
                              showlegend=g is z[0],line=dict(color=color,dash='dot',width=1),
                              hovertemplate=f"{g['members_n']} horizontales · {g['center']:.9g}<extra></extra>"),row=1,col=1)
    if event_zone and selected_event is not None:
        low,high=event_zone.get('low'),event_zone.get('high')
        if isinstance(low,(int,float)) and isinstance(high,(int,float)) and 0<low<=high:
            fig.add_shape(type='rect',x0=utc(max(start,selected_event)),x1=utc(end),y0=low,y1=high,fillcolor='#efc96d',opacity=.18,line=dict(color='#efc96d',width=1),row=1,col=1)
    if len(bub):
        visible=bub[bub.side.isin(side)]
        if len(visible):
            maxq=float(visible.quote.max())
            for tag,color,name in [('BUY',BUY,'Compra agresiva'),('SELL',SELL,'Venta agresiva')]:
                b=visible[visible.side==tag]
                if b.empty:continue
                custom=np.column_stack([b.quote,b.n,b.max_agg_quote,b.low,b.high])
                fig.add_trace(go.Scattergl(x=utc(b.bucket_ms),y=b.price,mode='markers',name=name,
                          marker=dict(size=b.quote,sizemode='area',sizeref=2*maxq/(45**2),sizemin=3,
                                      color=color,opacity=.47,line=dict(color=color,width=.6)),
                          customdata=custom,hovertemplate='Precio VWAP %{y:.9g}<br>Notional %{customdata[0]:,.0f} USDT<br>aggTrades %{customdata[1]:,.0f}<br>Mayor aggTrade %{customdata[2]:,.0f} USDT<br>Rango %{customdata[3]:.9g}–%{customdata[4]:.9g}<extra></extra>'),row=1,col=1)
    if len(minute):
        fig.add_trace(go.Bar(x=utc(minute.minute_ms+30_000),y=minute.delta,name='Delta observado 1m',
                      marker=dict(color=[BUY if x>=0 else SELL for x in minute.delta],opacity=[.9 if c else .3 for c in minute.complete])),row=2,col=1)
        for i,(_,g) in enumerate(minute.groupby('segment',sort=False)):
            fig.add_trace(go.Scatter(x=utc(g.minute_ms+30_000),y=g.cvd,mode='lines+markers',name='CVD por segmento',
                          line=dict(color='#9f9cff',width=1.5),marker=dict(size=3),showlegend=i==0,connectgaps=False),row=3,col=1)
    # Unobserved gaps shaded: interval complements of conservative first/last trade coverage.
    cursor=start
    for g in segments.itertuples(index=False):
        a=max(start,int(g.start_ms));b=min(end,int(g.end_ms))
        if a>cursor:fig.add_vrect(x0=utc(cursor),x1=utc(a),fillcolor='#9ba0ad',opacity=.09,line_width=0,row='all',col=1)
        cursor=max(cursor,b)
    if cursor<end:fig.add_vrect(x0=utc(cursor),x1=utc(end),fillcolor='#9ba0ad',opacity=.09,line_width=0,row='all',col=1)
    if selected_event is not None and start<=selected_event<=end:
        fig.add_shape(type='line',x0=utc(selected_event),x1=utc(selected_event),y0=0,y1=1,xref='x',yref='paper',
                      line=dict(color='#eecc6f',dash='dash',width=1.5))
    fig.update_xaxes(range=[utc(start),utc(end)],rangeslider_visible=False)
    fig.update_yaxes(title_text='Delta USDT',row=2,col=1)
    fig.update_yaxes(title_text='CVD USDT',row=3,col=1)
    fig.update_layout(height=740,margin=dict(l=5,r=5,t=20,b=10),legend=dict(orientation='h'),hovermode='closest',
                      uirevision=f'{tf}')
    return fig


def render(st,folder,radar,parent):
    st.subheader('LUX LIVE V1.2 · Order Flow Bubbles')
    st.caption('Binance USD-M Futures · operaciones ejecutadas · mapa horizontal V2 original · sin órdenes.')
    m=v.readj(folder/'snapshot.json')
    now=v.now_ms()
    live=bool(m and m.get('version')==v.VERSION and -5000<=now-m['created_ms']<=30000 and m.get('connected'))
    r=v.readj(radar/'snapshot.json') or {}
    parent_snap=v.readj(parent/'snapshot.json') or {}
    if not m:
        st.info('Iniciá el recolector V1.2. Conservá V1 y V1.1 activos para la selección dinámica.')
        st.code('python -u -m engine.live.data.quant_features_lux_horizontal_live_v12',language='bash')
        return
    a=st.columns(4)
    a[0].metric('Feed Binance','Conectado' if live else 'No vigente')
    a[1].metric('Suscripciones',f"{m.get('active_count',0) if live else 0}/{m.get('max_symbols',0)}")
    a[2].metric('Radar','Vigente' if m.get('radar_fresh') and live else 'Sin selección nueva')
    a[3].metric('Datos locales',f"{m.get('storage_bytes',0)/1024**2:,.1f} MiB")
    if not live:st.warning('El feed no está vigente. Los datos almacenados siguen siendo históricos, no representan actividad actual.')
    if m.get('error'):st.caption(m['error'])
    st.caption(f"Actualización {fmt_time(m.get('created_ms'))} · primera celda conservada {fmt_time(m.get('first_bucket_ms'))} · retención máxima {m.get('retention_hours')}h, sujeta a disco.")
    dbpath=folder/'aggflow.sqlite3'
    try:db=q.connect_read(dbpath)
    except (OSError,ValueError,sqlite3.Error) as e:st.info(f'Base aún no disponible: {e}');return
    try:
        tracked={x['symbol']:x for x in m.get('statuses',[])}
        choices=set(tracked)
        choices.update(x['symbol'] for x in r.get('rows',[]) if v.valid_symbol(x.get('symbol')))
        choices.update(x['symbol'] for x in parent_snap.get('statuses',[]) if v.valid_symbol(x.get('symbol')))
        choices.update(x[0] for x in db.execute('SELECT symbol FROM watermarks'))
        if not choices:st.info('Esperando el primer universo de símbolos.');return
        choices=sorted(choices)
        if st.session_state.get('lux12_symbol') not in choices:st.session_state['lux12_symbol']='BTCUSDT' if 'BTCUSDT' in choices else choices[0]
        a=st.columns([2,1])
        s=a[0].selectbox('Moneda',choices,key='lux12_symbol')
        if a[1].button('Capturar esta moneda 30 min',key='lux12_manual',use_container_width=True):
            try:
                t=v.now_ms();v.writej(folder/'watch_request.json',dict(symbol=s,created_ms=t,until_ms=t+30*v.MIN))
                st.success('Solicitud guardada. '+('El worker la leerá en el próximo ciclo de selección (hasta 15 s).' if live else 'El worker debe estar activo antes de que venza en 30 minutos.'))
            except OSError as e:st.error(f'No se pudo enviar la solicitud: {e}')
        info=tracked.get(s,{})
        st.caption(f"Captura de {s}: {info.get('status','No seleccionada') if live else 'Sin feed vigente'} · última operación {fmt_time(info.get('last_trade_ms'))} · {info.get('reason','—')}")
        events=q.event_refs(db,s)
        event_options=['live']+events.id.tolist()
        names={x.id:f"{fmt_time(x.observed_ms)} · {x.kind}" for x in events.itertuples()}
        if st.session_state.get('lux12_anchor') not in event_options:st.session_state['lux12_anchor']='live'
        anchor=st.selectbox('Ventana',event_options,format_func=lambda k:'Último mercado observado' if k=='live' else names[k],key='lux12_anchor')
        a=st.columns(4)
        look=a[0].selectbox('Historial (min)',[15,30,60,120,240,360],index=3,key='lux12_window')
        tf=a[1].selectbox('Precio',['30m cerradas','1m observadas'],key='lux12_tf')
        sec=a[2].selectbox('Agrupar tiempo (s)',[5,15,30,60],index=1,key='lux12_sec')
        band=a[3].selectbox('Agrupar precio (bps)',[1,2,5,10,20],index=2,key='lux12_band')
        a=st.columns(3)
        minq=a[0].number_input('Notional mínimo de burbuja (USDT)',min_value=0.,max_value=100_000_000.,value=1000.,step=500.,key='lux12_min')
        side=a[1].multiselect('Lado agresor',['BUY','SELL'],default=['BUY','SELL'],format_func=lambda k:'Compra' if k=='BUY' else 'Venta',key='lux12_side')
        count=a[2].selectbox('Máximo burbujas',[200,500,1000,2000],index=1,key='lux12_count')
        event=None;event_zone=None
        if anchor!='live':
            item=events[events.id==anchor]
            if len(item):
                event=int(item.iloc[0].observed_ms)
                try:event_zone=json.loads(item.iloc[0].context)
                except (ValueError,TypeError):event_zone=None
                st.caption('Ventana del evento: incluye hasta 15 minutos posteriores, únicamente si fueron capturados.')
        # Freeze end to completed minute for exact totals; last partial 5s cells may display in live view.
        end=min(now,event+15*v.MIN) if event is not None else now
        start=event-look*v.MIN if event is not None else end-look*v.MIN
        end=end//v.BIN_MS*v.BIN_MS
        if end<=start:start=end-look*v.MIN
        minute=q.minutes(db,s,start,end)
        metrics=q.summary(minute,start,end)
        if look<30:
            context=q.minutes(db,s,min(start,end-30*v.MIN),end)
            ctx=q.summary(context,min(start,end-30*v.MIN),end)
            metrics['latest']=ctx['latest'];metrics['relative']=ctx['relative']
        segments=q.coverage_intervals(db,s,start,end)
        bub=q.bubbles(db,s,start,end,sec,band,minq,count,side)
        a=st.columns(4)
        has=metrics['messages']>0
        a[0].metric('Compra agresiva',short(metrics['buy'])+' USDT' if has else '—')
        a[1].metric('Venta agresiva',short(metrics['sell'])+' USDT' if has else '—')
        a[2].metric('Delta observado',short(metrics['delta'])+' USDT' if has else '—')
        a[3].metric('Minutos con continuidad',f"{metrics['complete_minutes']}/{metrics['expected_minutes']}")
        st.caption('Totales de todos los minutos cerrados capturados (incluye minutos parciales observados). No dependen del filtro de burbujas. Sin captura no se muestra cero.')
        if metrics['expected_minutes']:
            st.progress(min(1,metrics['complete_minutes']/metrics['expected_minutes']),text='Continuidad de captura en la ventana (no certifica cobertura total del exchange)')
        if minute.empty and bub.empty:st.info('No hay operaciones guardadas para esta ventana. Podés solicitar la captura; no se inventan datos retrospectivos.')
        par=v.readj(parent/'state'/(s+'.json'))
        show_zones=bool(par and event is None and par.get('last_ms',0)==((now-5000)//1_800_000)*1_800_000 and par.get('last_ms',0)<=end and 'V2' in par.get('maps',{}))
        if event is not None:st.caption('En eventos pasados sólo se dibuja la zona congelada en el registro, si existe. El mapa V2 actual no se proyecta hacia atrás.')
        elif par and not show_zones:st.caption('Mapa estructural aún no disponible para esta ventana.')
        st.plotly_chart(fig_flow(par,minute,bub,segments,start,end,tf,side,event,show_zones,event_zone),use_container_width=True)
        st.caption(f'{len(bub)} burbujas · tamaño por importe dentro de la vista, precio VWAP de cada celda. Gris = tramo sin continuidad observada. CVD reiniciado por segmento; zonas actuales no reconstruyen el pasado.')
        st.subheader('Esfuerzo de agresores · último minuto con continuidad')
        z=metrics['latest']
        if z is None:st.info('Esperando un minuto cerrado reciente con continuidad.')
        else:
            a=st.columns(4)
            a[0].metric('Volumen vs 20 min previos',num(metrics['relative'])+('×' if metrics['relative'] is not None else ''))
            a[1].metric('Delta relativo',num(z['delta_pct'])+'%')
            a[2].metric('Avance del precio',num(z['move_bps'])+' bps')
            a[3].metric('Hora UTC',fmt_time(z['minute_ms']))
            a=st.columns(2)
            a[0].metric('Avance arriba / 100k compras',num(z['up_bps_per_100k'])+' bps')
            a[1].metric('Avance abajo / 100k ventas',num(z['down_bps_per_100k'])+' bps')
            st.caption('Ratios descriptivos de precio y agresión ejecutada. Mucho flujo con poco avance es una hipótesis de absorción, no prueba de liquidez pasiva ni señal validada.')
        with st.expander('Monedas capturadas y auditoría'):
            st.dataframe(pd.DataFrame(m.get('statuses',[])),use_container_width=True,hide_index=True)
            st.write(m.get('counters',{}))
            if not segments.empty:st.dataframe(segments,use_container_width=True,hide_index=True)
            if not events.empty:st.dataframe(events.drop(columns='context'),use_container_width=True,hide_index=True)
        with st.expander('Burbujas y exportación de ventana'):
            st.dataframe(bub,use_container_width=True,hide_index=True)
            st.download_button('CSV burbujas visibles',bub[bub.side.isin(side)].to_csv(index=False).encode('utf-8-sig'),f'{s}_bubbles.csv','text/csv',key='lux12_export_b')
            st.download_button('CSV flujo 1m observado',minute.to_csv(index=False).encode('utf-8-sig'),f'{s}_flow_1m.csv','text/csv',key='lux12_export_m')
    except (OSError,ValueError,KeyError,sqlite3.Error) as e:st.warning(f'No fue posible cargar la ventana: {e}')
    finally:db.close()


def render_lux_live_v12(st,root):
    base=Path(root).parent
    def view():render(st,base/'lux_horizontal_live_v12',base/'lux_horizontal_live_v11',base/'lux_horizontal_live_v1')
    if hasattr(st,'fragment'):
        @st.fragment(run_every=10)
        def refreshed():view()
        refreshed()
    else:
        st.button('Actualizar flujo',key='lux12_refresh');view()
