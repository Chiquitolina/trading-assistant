"""V1.2.1 unified inspection. Reuses V1, V1.1 and V1.2 without changing workers."""
import json
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from engine.live.data import quant_features_lux_horizontal_live_v12 as v
from engine.live.data import quant_features_lux_horizontal_live_v12_query as q
from engine.live.data.quant_features_lux_horizontal_live_v11 import groups
from dashboard.views.quant_features_lux_horizontal_live_v1_view import LABELS, COLORS, fmt_time, utc
from dashboard.views.quant_features_lux_horizontal_live_v11_view import STATES
from dashboard.views import quant_features_lux_horizontal_live_v121_helpers as h

BUY='#30c79b';SELL='#ed7182';FOCUS='#f2c56e'

def short(x):
    if not h.finite(x):return '—'
    a=abs(x)
    return f'{x/1e6:,.2f}M' if a>=1e6 else f'{x/1e3:,.1f}k' if a>=1e3 else f'{x:,.1f}'

def num(x,d=2,suffix=''):
    return f'{x:.{d}f}{suffix}' if h.finite(x) else '—'
def px(x):return f'{x:.9g}' if h.finite(x) else '—'

def candles(fig,b,t,name,row=None):
    if b.empty:return
    trace=go.Candlestick(x=utc(t),open=b.open,high=b.high,low=b.low,close=b.close,name=name,
                       increasing_line_color=BUY,decreasing_line_color=SELL,showlegend=False)
    if row:fig.add_trace(trace,row=row,col=1)
    else:fig.add_trace(trace)

def zone_draw(fig,zones,price,start,end,focus_id=None,row=None,limits=None):
    for g in zones:
        left=max(start,g['first_seen_ms'])
        if left>=end:continue
        if limits and (g['high']<limits[0] or g['low']>limits[1]):continue
        focused=g['zone_id']==focus_id
        tag=h.zone_side(g,price)
        color=FOCUS if focused else COLORS[tag]
        # Keep context without expanding the micro-scale. Only visible
        # part of the original band is shaded; center retains true price.
        lo=max(g['low'],limits[0]) if limits else g['low']
        hi=min(g['high'],limits[1]) if limits else g['high']
        kwargs=dict(row=row,col=1) if row else {}
        fig.add_shape(type='rect',x0=utc(left),x1=utc(end),y0=lo,y1=hi,fillcolor=color,
                      opacity=.09 if focused else .035,line=dict(width=0),layer='below',**kwargs)
        for edge in (g['low'],g['high']):
            if limits and not limits[0]<=edge<=limits[1]:continue
            fig.add_shape(type='line',x0=utc(left),x1=utc(end),y0=edge,y1=edge,
                          line=dict(color=color,width=1 if focused else .7,dash='dot'),opacity=.72 if focused else .4,**kwargs)
        if not limits or limits[0]<=g['center']<=limits[1]:
            trace=go.Scatter(x=[utc(left),utc(end)],y=[g['center']]*2,mode='lines',
                             name='Zona foco' if focused else LABELS[tag],showlegend=False,
                             line=dict(color=color,width=1.8 if focused else 1,dash='solid' if focused else 'dot'),
                             hovertemplate=f"{LABELS[tag]} · {px(g['low'])}–{px(g['high'])}<extra></extra>")
            if row:fig.add_trace(trace,row=row,col=1)
            else:fig.add_trace(trace)

def chart_style(fig,height,revision):
    fig.update_layout(height=height,margin=dict(l=5,r=4,t=8,b=14),hovermode='closest',
                      legend=dict(orientation='h',y=1.015,x=0,font=dict(size=10)),uirevision=revision)
    fig.update_xaxes(rangeslider_visible=False,showgrid=False)
    fig.update_yaxes(side='right',gridcolor='rgba(150,150,160,.12)')
    return fig

def context_chart(par,zones,focus,price,quote_ms,days,start,end,symbol,current):
    fig=go.Figure()
    b=pd.DataFrame(par['bars'],columns=h.COLS).tail(days*48)
    if b.empty:return chart_style(fig,490,symbol+str(days))
    left=int(b.close_ms.iloc[0])-h.STEP;right=max(int(b.close_ms.iloc[-1]),quote_ms or 0)
    candles(fig,b,b.close_ms-h.STEP//2,'30m cerradas')
    zone_draw(fig,h.related_zones(zones,price,focus,2),price,left,right,focus['zone_id'] if focus else None)
    a=max(left,start);c=min(right,end)
    if a<c:fig.add_vrect(x0=utc(a),x1=utc(c),fillcolor='#8c9ef3',opacity=.08,line_width=0,layer='below')
    if current and quote_ms:
        fig.add_trace(go.Scatter(x=[utc(quote_ms)],y=[price],mode='markers',marker=dict(color='#fff',size=6),
                                 name='Último precio radar',showlegend=False))
    fig.update_xaxes(range=[utc(left),utc(right+h.STEP//2)])
    return chart_style(fig,490,f'{symbol}-map-{days}-{focus["zone_id"] if focus else ""}')

def micro_chart(minute,bub,segments,start,end,tf,zones,focus,price,event,event_zone,symbol,auto):
    fig=make_subplots(rows=3,cols=1,shared_xaxes=True,vertical_spacing=.045,row_heights=[.69,.16,.15])
    c=h.aggregate_candles(minute,tf)
    candles(fig,c,c.start_ms+tf*h.MIN//2,f'{tf}m observadas',1)
    partial=minute[~minute.complete.astype(bool)] if len(minute) else minute
    if not partial.empty:
        fig.add_trace(go.Scatter(x=utc(partial.last_ms),y=partial.close,mode='markers',name='Minuto parcial',
                                 marker=dict(color='#a4a5b4',size=4,symbol='x')),row=1,col=1)
    limits=h.focus_limits(c,bub,minute,focus if event is None else None)
    if event is None and price and limits:
        zone_draw(fig,h.related_zones(zones,price,focus,2),price,start,end,focus['zone_id'] if focus else None,row=1,limits=limits if auto else None)
    elif event_zone and event is not None and limits:
        lo,hi=event_zone.get('low'),event_zone.get('high')
        if h.finite(lo) and h.finite(hi) and 0<lo<=hi:
            frozen=dict(low=lo,high=hi,center=(lo+hi)/2,first_seen_ms=event,zone_id='event')
            zone_draw(fig,[frozen],(lo+hi)/2,start,end,'event',row=1,limits=limits if auto else None)
    if len(bub):
        maxq=float(bub.quote.max())
        for tag,color,name in [('BUY',BUY,'Compras'),('SELL',SELL,'Ventas')]:
            b=bub[bub.side==tag].sort_values('quote',ascending=False)
            if b.empty:continue
            custom=np.column_stack([b.quote,b.n,b.max_agg_quote,b.low,b.high])
            fig.add_trace(go.Scattergl(x=utc(b.bucket_ms),y=b.price,mode='markers',name=name,
                    marker=dict(size=b.quote,sizemode='area',sizeref=2*maxq/(29**2),sizemin=3,
                                color=color,opacity=.61,line=dict(color=color,width=.45)),
                    customdata=custom,hovertemplate='VWAP %{y:.9g}<br>Importe %{customdata[0]:,.0f} USDT<br>aggTrades %{customdata[1]:,.0f}<br>Mayor aggTrade %{customdata[2]:,.0f} USDT<br>Rango %{customdata[3]:.9g}–%{customdata[4]:.9g}<extra></extra>'),row=1,col=1)
    if len(minute):
        fig.add_trace(go.Bar(x=utc(minute.minute_ms+30_000),y=minute.delta,name='Delta 1m',showlegend=False,
                      marker=dict(color=[BUY if x>=0 else SELL for x in minute.delta],
                                  opacity=[.85 if x else .25 for x in minute.complete])),row=2,col=1)
        for _,g in minute.groupby('segment',sort=False):
            fig.add_trace(go.Scatter(x=utc(g.minute_ms+30_000),y=g.cvd,mode='lines+markers',showlegend=False,
                                      line=dict(color='#a7a4ff',width=1.5),marker=dict(size=3),connectgaps=False),row=3,col=1)
    cursor=start
    for g in segments.itertuples(index=False):
        a=max(start,int(g.start_ms));b=min(end,int(g.end_ms))
        if a>cursor:fig.add_vrect(x0=utc(cursor),x1=utc(a),fillcolor='#9ba0ad',opacity=.08,line_width=0,row='all',col=1)
        cursor=max(cursor,b)
    if cursor<end:fig.add_vrect(x0=utc(cursor),x1=utc(end),fillcolor='#9ba0ad',opacity=.08,line_width=0,row='all',col=1)
    if event is not None and start<=event<=end:
        fig.add_shape(type='line',x0=utc(event),x1=utc(event),y0=0,y1=1,xref='x',yref='paper',line=dict(color=FOCUS,dash='dash'))
    fig.update_xaxes(range=[utc(start),utc(end)])
    if auto and limits:fig.update_yaxes(range=limits,row=1,col=1)
    fig.update_yaxes(title_text='Delta',row=2,col=1)
    fig.update_yaxes(title_text='CVD',row=3,col=1)
    chart_style(fig,490,f'{symbol}-micro-{tf}-{event}-{auto}-{focus["zone_id"] if focus else ""}-{end if auto else ""}')
    return fig,limits

def labeled(s):
    return STATES.get(s,s)

def colorbar(st,label,value,color,caption=None):
    # Only constant labels/colors and validated numeric values are interpolated.
    if not h.finite(value):st.caption(f'{label} · —');return
    vbar=min(100.,max(0.,float(value)))
    st.markdown(f"""<div style="margin:5px 0 10px">
      <div style="display:flex;justify-content:space-between;font-size:.82rem;margin-bottom:4px">
      <span>{label}</span><strong>{caption or f'{value:.0f}%'}</strong></div>
      <div role="progressbar" aria-valuenow="{vbar:.1f}" aria-valuemin="0" aria-valuemax="100"
       style="height:6px;border-radius:5px;background:rgba(150,150,160,.20)">
       <div style="width:{vbar:.2f}%;height:6px;border-radius:5px;background:{color}"></div></div></div>""",
       unsafe_allow_html=True)

def diagnostic_panel(st,d,row,zone,fresh):
    with st.container():
        st.markdown('**Diagnóstico del contacto**')
        if row and fresh:
            st.write(f"{LABELS[row['side']]} · {labeled(row['state'])} · {num(row['distance_pct'],3,'%')} a banda")
        else:st.caption('Sin zona vigente vinculada al flujo de esta ventana.')
        if d['buy_pct'] is None:st.caption('Esperando un minuto cerrado con continuidad.')
        else:
            a=st.columns(2)
            colorbar(a[0],'Compras agresivas',d['buy_pct'],BUY)
            colorbar(a[1],'Ventas agresivas',d['sell_pct'],SELL)
            colorbar(st,'Desplazamiento / rango',d['efficiency'],FOCUS)
            a=st.columns(2)
            a[0].metric('Avance neto',num(d['move'],2,' bps'))
            a[1].metric('Volumen / mediana 20m',num(d['relative'],2,'×'))
            st.caption(f"Último minuto continuo {fmt_time(d['minute_ms'])} · desplazamiento = |cierre−apertura| / rango.")
        if row and fresh and h.finite(row.get('compression_2h')):
            ratio=row['compression_2h']
            colorbar(st,'Compresión PRE 2h · escala 0–2×',min(100,ratio*50),'#719cf3',num(ratio,2,'×'))
        if d['tone']=='watch':st.warning(d['label'])
        else:st.caption(d['label'])
        with st.expander('Criterio experimental',expanded=False):
            st.caption('Contacto con banda conocida y apertura del minuto en el lado de llegada, ≥65% agresión del lado, volumen ≥2× mediana previa, desplazamiento ≤25% del rango y avance neto ≤2 bps en magnitud. No prueba absorción ni genera señal. PRE es informativo, no requisito del diagnóstico.')


def structure_panel(st,row,focus,current):
    st.markdown('**Contexto estructural**')
    if not row or not current:
        st.caption('Esperando mapa y cotización vigentes; el contexto anterior no es una señal actual.');return
    a=st.columns(4)
    for c,k,l in zip(a,('compression_2h','compression_4h','compression_6h','last_volume_ratio'),('PRE 2h','PRE 4h','PRE 6h','Vol. 30m')):
        c.metric(l,num(row.get(k),2,'×'))
    st.caption('PRE ≤1 = compresión relativa. Vol. 30m se compara con mediana de 20 velas anteriores.')
    if focus:
        a=st.columns(4)
        a[0].metric('ROOM ↑',num(row.get('room_up'),2,'%'))
        a[1].metric('ROOM ↓',num(row.get('room_down'),2,'%'))
        touches=row.get('touches')
        a[2].metric('Toques',('≥' if not row.get('quality_complete') else '')+str(touches) if touches is not None else '—')
        a[3].metric('Edad',num(row.get('age_h'),1,'h'))
        st.caption(f"{row.get('anchors','—')} anclajes · {row.get('members','—')} niveles · {row.get('families','—')}")

def radar_panel(st,rows,r,tracked,now):
    with st.expander('Radar de oportunidades · universo 30m',expanded=False):
        a=st.columns(4)
        a[0].metric('Monedas con zonas vigentes',len({x['symbol'] for x in rows}))
        a[1].metric('En contacto',len({x['symbol'] for x in rows if x['side']=='EN_BANDA'}))
        a[2].metric('Llegadas nuevas',len({x['symbol'] for x in rows if x['state']=='CONTACTO_NUEVO'}))
        a[3].metric('PRE 2h ≤1',len({x['symbol'] for x in rows if h.finite(x.get('compression_2h')) and x['compression_2h']<=1}))
        a=st.columns(3)
        threshold=a[0].slider('Distancia máxima (%)',.1,3.,.5,.1,key='lux121_dist')
        side=a[1].selectbox('Ubicación',['Todos','ARRIBA','ABAJO','EN_BANDA'],format_func=lambda k:LABELS.get(k,k),key='lux121_side')
        search=a[2].text_input('Buscar en radar',key='lux121_search')
        a=st.columns(2)
        new=a[0].checkbox('Sólo nuevas llegadas',key='lux121_new')
        comp=a[1].checkbox('Sólo PRE 2h ≤1',key='lux121_comp')
        ranked=h.ranked_rows(rows,threshold,side,search,new,comp)
        if ranked:
            table=pd.DataFrame([{'Símbolo':x['symbol'],'Estado':labeled(x['state']),'Zona':LABELS[x['side']],
                'Dist. %':round(x['distance_pct'],4),'Horizontal':x['center'],'PRE 2h':x.get('compression_2h'),
                'Toques':x.get('touches'),'ROOM ↑ %':x.get('room_up'),'ROOM ↓ %':x.get('room_down'),
                'Captura':tracked.get(x['symbol'],{}).get('status','No seleccionada')} for x in ranked])
            st.dataframe(table,hide_index=True,use_container_width=True,height=300)
            st.caption('Elegí el símbolo del radar en el selector de arriba; el mapa y el flujo compartirán esa selección.')
        else:st.info('No hay coincidencias vigentes.')

def render(st,folder,radar,parent):
    st.subheader('LUX LIVE V1.2.1 · Horizontales y Order Flow')
    m=v.readj(folder/'snapshot.json') or {}
    r=v.readj(radar/'snapshot.json') or {}
    parent_snap=v.readj(parent/'snapshot.json') or {}
    now=v.now_ms()
    live=bool(m.get('version')==v.VERSION and -5000<=now-m.get('created_ms',0)<=30000 and m.get('connected'))
    rows=h.valid_rows(r,now)
    tracked={x['symbol']:x for x in m.get('statuses',[])}
    status={x['symbol']:x for x in parent_snap.get('statuses',[])}
    structure_count=sum(x.get('last_ms')==h.cutoff(now) for x in status.values())
    a=st.columns(4)
    a[0].metric('Feed Binance','Conectado' if live else 'No vigente')
    a[1].metric('Captura aggTrades',f"{m.get('active_count',0) if live else 0}/{m.get('max_symbols',0)}")
    a[2].metric('Estructuras al día',f"{structure_count}/{parent_snap.get('requested',290)}")
    a[3].metric('Radar utilizable',f"{len({x['symbol'] for x in rows})}/{r.get('requested',290)}")
    st.caption(f"Flujo {fmt_time(m.get('created_ms'))} · radar {fmt_time(r.get('created_ms'))} · datos locales {m.get('storage_bytes',0)/1024**2:.1f} MiB")
    if not live:st.warning('Captura no vigente. El mapa puede seguir disponible; el flujo conservado es histórico.')
    db=None
    try:
        try:db=q.connect_read(folder/'aggflow.sqlite3')
        except (OSError,ValueError,sqlite3.Error):pass
        choices=set(tracked)|set(status)|{x['symbol'] for x in rows}
        if db:choices.update(x[0] for x in db.execute('SELECT symbol FROM watermarks'))
        choices=sorted(s for s in choices if v.valid_symbol(s))
        if not choices:st.info('Esperando que los motores publiquen sus símbolos.');return
        best={}
        for x in h.ranked_rows(rows,3.):
            best.setdefault(x['symbol'],x)
        # Stable options, shared selection across both charts; search by symbol.
        def choice_name(s):
            x=best.get(s);capture=tracked.get(s,{}).get('status')=='RECIBIENDO' and live
            return s+(' · capturando' if capture else '')+(f" · {labeled(x['state'])} {x['distance_pct']:.2f}%" if x else '')
        if st.session_state.get('lux121_symbol') not in choices:
            old=st.session_state.get('lux12_symbol')
            st.session_state['lux121_symbol']=old if old in choices else 'BTCUSDT' if 'BTCUSDT' in choices else choices[0]
        a=st.columns([2,1])
        s=a[0].selectbox('Moneda',choices,key='lux121_symbol',format_func=choice_name)
        if a[1].button('Capturar moneda · 30 min',key='lux121_capture',use_container_width=True):
            try:
                t=v.now_ms();v.writej(folder/'watch_request.json',dict(symbol=s,created_ms=t,until_ms=t+30*v.MIN))
                st.success('Solicitud guardada; el recolector activo la leerá en el próximo ciclo.')
            except OSError as e:st.error(f'No se pudo solicitar captura: {e}')
        info=tracked.get(s,{})
        receiving=bool(live and info.get('status')=='RECIBIENDO' and h.finite(info.get('last_trade_ms')) and -5000<=now-info['last_trade_ms']<=60000)
        st.caption(f"{s} · {info.get('status','No seleccionada') if live else 'Sin feed vigente'} · última ejecución {fmt_time(info.get('last_trade_ms'))}")
        radar_panel(st,rows,r,tracked if live else {},now)
        events=q.event_refs(db,s) if db else pd.DataFrame(columns=['id','observed_ms','kind','context'])
        options=['live']+events.id.tolist()
        label={x.id:f"{fmt_time(x.observed_ms)} · {labeled(x.kind)}" for x in events.itertuples()}
        if st.session_state.get('lux121_event') not in options:st.session_state['lux121_event']='live'
        a=st.columns([2,1,1,1])
        anchor=a[0].selectbox('Ventana',options,key='lux121_event',format_func=lambda k:'Mercado actual' if k=='live' else label[k])
        days=a[1].selectbox('Contexto 30m (días)',[1,2,3,5,7],index=2,key='lux121_days')
        look=a[2].selectbox('Detalle (min)',[15,30,60,120,240,360],key='lux121_window')
        tf=a[3].selectbox('Velas detalle',['1m','5m'],key='lux121_tf')
        with st.expander('Ajustes de burbujas y escala',expanded=False):
            a=st.columns(3)
            sec=a[0].selectbox('Agrupar tiempo (s)',[5,15,30,60],key='lux121_sec')
            band=a[1].selectbox('Agrupar precio (bps)',[1,2,5,10,20],key='lux121_band')
            mode=a[2].selectbox('Filtro de burbujas',['Mayores de la ventana','Mínimo manual USDT'],key='lux121_mode')
            a=st.columns(3)
            count=a[0].selectbox('Máximo visible',[100,180,300,500,1000,2000],index=1,key='lux121_count')
            side=a[1].multiselect('Agresor',['BUY','SELL'],default=['BUY','SELL'],format_func=lambda k:'Compra' if k=='BUY' else 'Venta',key='lux121_aggr')
            minq=a[2].number_input('Mínimo USDT por celda',min_value=0.,max_value=100_000_000.,value=25000.,step=1000.,key='lux121_min',disabled=mode!='Mínimo manual USDT')
            a=st.columns(2)
            auto=a[0].checkbox('Zoom vertical al precio observado',value=True,key='lux121_auto')
            trim=a[1].checkbox('Ajustar inicio a captura disponible',value=True,key='lux121_trim')
            st.caption('Mayores de la ventana: top N celdas agregadas por importe, relativo a cada moneda; no son órdenes individuales ni un umbral estadístico de absorción.')
        event=None;event_zone=None
        if anchor!='live':
            item=events[events.id==anchor].iloc[0]
            event=int(item.observed_ms)
            try:event_zone=json.loads(item.context)
            except (ValueError,TypeError):pass
        end=(min(now,event+15*v.MIN) if event is not None else now)//v.BIN_MS*v.BIN_MS
        start=event-look*v.MIN if event is not None else end-look*v.MIN
        if end<=start:start=end-look*v.MIN
        if db:
            minute=q.minutes(db,s,start,end)
            metrics=q.summary(minute,start,end)
            recent=q.minutes(db,s,min(start,end-30*v.MIN),end) if look<30 else minute
            ctx=q.summary(recent,min(start,end-30*v.MIN) if look<30 else start,end)
            metrics['latest']=ctx['latest'];metrics['relative']=ctx['relative']
            segments=q.coverage_intervals(db,s,start,end)
            bub=q.bubbles(db,s,start,end,sec,band,minq if mode=='Mínimo manual USDT' else 0,count,side)
        else:
            minute=recent=pd.DataFrame(columns=['minute_ms','complete','low','high','close','open','segment'])
            metrics=dict(expected_minutes=max(0,end//v.MIN-(start+v.MIN-1)//v.MIN),complete_minutes=0,buy=None,sell=None,delta=None,messages=0,latest=None,relative=None)
            segments=pd.DataFrame(columns=['start_ms','end_ms'])
            bub=pd.DataFrame(columns=q.BUBBLE_COLS)
        # Preserve requested-window coverage; crop only leading uncaptured display area.
        display_start=start
        if trim and event is None:
            observed=[]
            if len(minute):observed.append(int(minute.minute_ms.min()))
            if len(bub):observed.append(int(bub.bucket_ms.min()))
            if len(segments):observed.append(int(segments.start_ms.min()))
            if observed:display_start=max(start,min(min(observed),end-60_000))
        par=v.readj(parent/'state'/(s+'.json'))
        zrows=[x for x in rows if x['symbol']==s]
        current=bool(par and par.get('last_ms')==h.cutoff(now) and zrows and event is None
                     and all(x['structure_ms']==par['last_ms'] for x in zrows))
        focus=None;row=None;price=None;quote_ms=None;zones=[]
        if par and par.get('bars'):
            price=float(par['bars'][-1][4]);quote_ms=int(par['last_ms'])
            if event is None:
                zones=groups(par.get('maps',{}).get('V2',[]))
                if current:
                    price=zrows[0]['price'];quote_ms=zrows[0]['quote_ms']
                # Choose focus by side but keep stable selector, not changing ID options at refresh.
                a=st.columns([1,3])
                focus_side=a[0].selectbox('Zona foco',['Más próxima','ARRIBA','ABAJO','EN_BANDA'],
                          format_func=lambda k:LABELS.get(k,k),key='lux121_focus')
                allowed=[g for g in zones if focus_side=='Más próxima' or h.zone_side(g,price)==focus_side]
                if allowed:
                    focus=min(allowed,key=lambda g:(max(g['low']-price,price-g['high'],0),abs(g['center']-price)))
                    row=next((x for x in zrows if x['zone_id']==focus['zone_id']),None) if current else None
                    a[1].markdown(f"**{LABELS[h.zone_side(focus,price)]} · {px(focus['low'])} – {px(focus['high'])}**")
                    a[1].caption(f"Precio {'radar' if current else 'último cierre'}: {px(price)} · centro {px(focus['center'])}"+(' · mapa anterior/no vigente' if not current else ''))
                else:a[1].caption('No hay banda de ese lado en el mapa.')
            else:
                # Context candles end at event; current map must never appear in replay.
                par=dict(par,bars=[b for b in par['bars'] if b[0]<=event])
                if par['bars']:
                    price=float(par['bars'][-1][4]);quote_ms=int(par['bars'][-1][0])
                st.caption('Evento archivado: contexto hasta el evento; sólo banda registrada en su ventana de detalle.')
        a=st.columns(4)
        has=bool(metrics['messages'])
        for col,key,title in zip(a[:3],('buy','sell','delta'),('Compra agresiva','Venta agresiva','Delta observado')):
            col.metric(title,short(metrics[key])+' USDT' if has else '—')
        a[3].metric('Continuidad',f"{metrics['complete_minutes']}/{metrics['expected_minutes']} min")
        if metrics['expected_minutes']:
            st.progress(min(1.,metrics['complete_minutes']/metrics['expected_minutes']),
                        text='Continuidad en la ventana solicitada · minutos completos observados')
        st.caption('Totales sobre minutos terminados, incluidos parciales observados; no dependen de filtros de burbujas. No certifican exhaustividad del exchange.')
        # One analysis surface: structure on left, local flow on right.
        left,right=st.columns([.86,1.14])
        with left:
            st.markdown('**Mapa horizontal · 30m**')
            if par and par.get('bars') and price:
                if event is None and not current:st.caption('Último mapa conservado; no actualizado como señal actual.')
                st.plotly_chart(context_chart(par,zones,focus,price,quote_ms,days,display_start,end,s,current),
                                use_container_width=True,key='lux121_context')
                st.caption('Dorado: foco · naranja: resistencia · verde: soporte · azul: intervalo del detalle.')
            else:st.info('Sin velas 30m disponibles para este contexto.')
            structure_panel(st,row,focus,current)
        with right:
            st.markdown(f'**Contacto y flujo · {tf}**')
            if len(minute) or len(bub):
                fig,limits=micro_chart(minute,bub,segments,display_start,end,int(tf[0]),zones if current else [],
                                      focus if current else None,price,event,event_zone,s,auto)
                st.plotly_chart(fig,use_container_width=True,key='lux121_flow')
                if current and focus and auto and limits and (focus['low']<limits[0] or focus['high']>limits[1]):
                    st.caption(f"Parte o toda la banda foco queda fuera del zoom: {px(focus['low'])}–{px(focus['high'])}. Desactivá zoom vertical para verla completa.")
                if tf=='5m' and h.aggregate_candles(minute,5).empty:st.caption('Sin un bloque UTC de 5 minutos completos consecutivos; pasá a 1m para ver las velas disponibles.')
                st.caption(f'{len(bub)} celdas visibles · gris: falta de continuidad · delta 1m y CVD por segmento. {tf} sólo con minutos completos del mismo segmento.')
            else:st.info('Todavía no hay captura en esta ventana. Solicitá 30 min para esta moneda.')
            d=h.diagnosis(recent,metrics,focus,row,now,receiving and current and event is None)
            diagnostic_panel(st,d,row,focus,current)
        with st.expander('Auditoría, activaciones V3 y exportación',expanded=False):
            st.caption(f"Retención máxima {m.get('retention_hours','—')}h, sujeta a disco · primera celda {fmt_time(m.get('first_bucket_ms'))}")
            if m.get('error'):st.warning(m['error'])
            if parent_snap.get('ticker_error'):st.caption(str(parent_snap['ticker_error']))
            acts=[a for a in r.get('activations',[]) if a.get('symbol')==s] if current else []
            if acts:st.write('Activaciones V3 del último cierre (predicados brutos, no cartera):');st.json(acts,expanded=False)
            st.dataframe(pd.DataFrame(m.get('statuses',[])),hide_index=True,use_container_width=True)
            st.write(m.get('counters',{}))
            if not segments.empty:st.dataframe(segments,hide_index=True,use_container_width=True)
            if not events.empty:st.dataframe(events.drop(columns='context'),hide_index=True,use_container_width=True)
            a=st.columns(2)
            a[0].download_button('CSV burbujas visibles',bub.to_csv(index=False).encode('utf-8-sig'),f'{s}_bubbles.csv','text/csv',key='lux121_export_b')
            a[1].download_button('CSV flujo 1m',minute.to_csv(index=False).encode('utf-8-sig'),f'{s}_flow_1m.csv','text/csv',key='lux121_export_m')
    except (OSError,ValueError,KeyError,sqlite3.Error) as e:st.warning(f'No fue posible cargar la ventana: {e}')
    finally:
        if db:db.close()

def render_lux_live_v12(st,root):
    base=Path(root).parent
    def view():render(st,base/'lux_horizontal_live_v12',base/'lux_horizontal_live_v11',base/'lux_horizontal_live_v1')
    if hasattr(st,'fragment'):
        @st.fragment(run_every=10)
        def refreshed():view()
        refreshed()
    else:
        st.button('Actualizar flujo',key='lux121_refresh');view()
