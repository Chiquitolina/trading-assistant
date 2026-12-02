"""RSI Market Lab V1 dashboard. No Binance calls and no producer mutations."""
import json
import time
from datetime import datetime, timezone
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
import redis
from engine.live.data.redis_market_data_protocol import history_key, HEARTBEAT_KEY, STATUS_KEY, REPLAY_CLOCK_KEY
from engine.live.data.rsi_pump_p02_live_v1 import KEY as P02_KEY, fresh as p02_fresh
from engine.live.data.rsi_market_core import PREFIX, PERIODS, TF_MS, snapshot_key, boundary, closed_suffix, wilder, metrics

COLORS=['#16c784','#25bcb8','#899ab3','#f2a044','#f04465']
LABELS=['Oversold','Weak','Neutral','Strong','Overbought']


def date(ms):
    return datetime.fromtimestamp(ms/1000,timezone.utc).strftime('%d/%m %H:%M:%S UTC')


def zone(v,low,high):
    if v<=low: return 0
    if v>=high: return 4
    if v<40: return 1
    if v>=60: return 3
    return 2


def number(x, suffix=''):
    return '—' if x is None else f'{x:.1f}{suffix}'


def valid_snapshot(s,tf,source,now):
    return bool(s and s.get('version')==1 and s.get('tf')==tf and s.get('source_id')==source and s.get('close_ms')==boundary(now,tf,8000))


def render_rsi_market_lab(host='127.0.0.1',port=6379,db=0):
    mode=st.radio('Modo RSI Market Lab',['Live Monitor','Historical Replay','Exhaustion Scanner','RSI Structures V3.4','RSI Extreme Reaction V3.5','RSI Backtesting V3.5.1','Extreme Short Lab V1','Extreme Short Lab V2'],horizontal=True,key='rsi_market_mode')
    if mode=='Historical Replay':
        from dashboard.views.rsi_market_replay_view import render_replay
        render_replay()
    elif mode=='Exhaustion Scanner':
        sub=st.radio('Exhaustion',['Live Events','Event Registry'],horizontal=True,key='rsi_ex_submode')
        if sub=='Event Registry':
            from dashboard.views.rsi_market_registry_view import render_registry
            render_registry(host,port,db)
        else:
            from dashboard.views.rsi_market_exhaustion_view import render_exhaustion
            render_exhaustion(host,port,db)
    elif mode=='RSI Structures V3.4':
        from dashboard.views.rsi_market_structures_view import render_structures
        render_structures(host,port,db)
    elif mode=='RSI Extreme Reaction V3.5':
        from dashboard.views.rsi_market_extreme_view import render_extreme
        render_extreme()
    elif mode=='RSI Backtesting V3.5.1':
        from dashboard.views.rsi_market_backtest_v351_view import render_backtest
        render_backtest()
    elif mode=='Extreme Short Lab V1':
        from dashboard.views.rsi_extreme_short_view import render_extreme_short
        render_extreme_short()
    elif mode=='Extreme Short Lab V2':
        from dashboard.views.rsi_pump_divergence_view import render_pump_divergence
        render_pump_divergence()
    else:
        _render_live(host,port,db)


@st.fragment(run_every=5)
def _render_live(host='127.0.0.1',port=6379,db=0):
    st.markdown('## RSI Market Lab')
    st.caption('Binance Futures · Wilder RSI · Solo velas cerradas · Mercado transversal')
    client=redis.Redis(host=host,port=port,db=db,decode_responses=True,socket_timeout=5,socket_connect_timeout=3)
    try:
        raw=client.mget([f'{PREFIX}:status',STATUS_KEY,HEARTBEAT_KEY,REPLAY_CLOCK_KEY]+[snapshot_key(t) for t in TF_MS]+[P02_KEY,'rsi-market:v343:health'])
        status,producer=(json.loads(x) if x else {} for x in raw[:2]); snaps={tf:json.loads(x) if x else None for tf,x in zip(TF_MS,raw[4:4+len(TF_MS)])}
    except (redis.RedisError,ValueError) as e:
        st.error(f'Redis no disponible: {e}'); return
    if not status or status.get('phase')!='RUNNING' or not raw[2] or raw[3] or producer.get('phase')!='READY' or not producer.get('running'):
        st.warning(f'Monitor no disponible en vivo. Worker: {status.get("phase","OFFLINE")} · Productor: {producer.get("phase","OFFLINE")}'); return
    active=status.get('active_tfs',[])
    if not active: st.info('El productor no anuncia timeframes compatibles.'); return
    now=int(time.time()*1000); source=producer.get('service_id')
    from dashboard.views.rsi_market_pump_watch_view import render_pump_watch
    p02=None
    try:
        candidate,health=(json.loads(x) if x else {} for x in raw[-2:])
        if p02_fresh(candidate,health,producer,raw[2],raw[3],now): p02=candidate
    except (ValueError,TypeError,KeyError): pass
    watch_selected=render_pump_watch(snaps,active,source,now,valid_snapshot,date,p02)
    if watch_selected:
        st.session_state['rsi_market_tf']='1m'
        st.session_state['rsi_market_period']=6
        st.session_state['rsi_market_symbol']=watch_selected
    c1,c2,c3,c4=st.columns([1,1,1,1]); tf=c1.selectbox('Timeframe',list(TF_MS),index=1,key='rsi_market_tf'); period=c2.selectbox('RSI',PERIODS,index=2,key='rsi_market_period')
    # Different defaults for RSI6 without carrying incompatible widget state.
    lo=c3.number_input('Sobreventa',min_value=1,max_value=39,value=15 if period==6 else 30,key=f'rsi_market_lo_{period}')
    hi=c4.number_input('Sobrecompra',min_value=61,max_value=99,value=85 if period==6 else 70,key=f'rsi_market_hi_{period}')
    if tf not in active:
        st.warning(f'{tf} no está publicado por el productor. Disponibles: {", ".join(active)}.'); return
    snap=snaps[tf]
    if not valid_snapshot(snap,tf,source,now):
        st.info('Esperando el snapshot de la última vela cerrada. No se muestran datos desfasados como actuales.'); return
    rsi=f'rsi_{period}'; delta=f'delta_{period}'
    rows=snap['rows']; m=metrics(rows,period,lo,hi)
    st.caption(f'Cierre {date(snap["close_ms"])} · {snap["received"]}/{snap["expected"]} velas · {m["valid"]} RSI válidos · Próximo cierre {date(snap["close_ms"]+TF_MS[tf])}')
    if m['valid']<snap['expected']:
        st.warning('Cobertura parcial: los indicadores usan solo activos con RSI válido en este cierre. No se imputan faltantes.')
    if not m['valid']: return
    cols=st.columns(5)
    for col,(label,val) in zip(cols,[('RSI promedio',number(m['mean'])),('Mediana',number(m['median'])),('RSI > 50',number(m['above50'],'%')),('Sobrecomprados',m['overbought']),('Sobrevendidos',m['oversold'])]): col.metric(label,val)
    st.caption(f'Dispersión: {number(m["dispersion"])} · RSI en ascenso: {number(m["rising"],"%")}')
    df=pd.DataFrame(rows).dropna(subset=[rsi]).copy()
    for name in ('return_1h','return_4h','return_24h','volume_24h','quote_volume','relative_volume','atr_pct',delta): df[name]=pd.to_numeric(df[name],errors='coerce')
    df['zone']=df[rsi].map(lambda v:LABELS[zone(v,lo,hi)])
    df['percentile']=df[rsi].rank(pct=True)*100
    # Relative-to-BTC return uses exactly the same snapshot and timeframe.
    btc=df.loc[df.symbol=='BTCUSDT','return_1h']
    df['relative_btc']=df['return_1h']-btc.iloc[0] if len(btc) else float('nan')
    choices={'Volumen cotizado 24h (USDT)':'volume_24h','Volumen cotizado de vela (USDT)':'quote_volume','Volumen relativo (20 velas)':'relative_volume','Retorno 1h (%)':'return_1h','Retorno 4h (%)':'return_4h','Retorno 24h (%)':'return_24h','Delta RSI (1 vela)':delta,'ATR 14 (%)':'atr_pct','Retorno 1h menos BTC (pp)':'relative_btc','Percentil RSI':'percentile'}
    # For short TF, the canonical history may not cover 24h. Use the last
    # closed hourly window only when its timestamp is no later than the selected close.
    h=snaps['1h']; hourly=False
    if df.volume_24h.isna().all() and h and h.get('source_id')==source and 0<=snap['close_ms']-h['close_ms']<TF_MS['1h']:
        df['volume_24h']=df.symbol.map({r['symbol']:r['volume_24h'] for r in h['rows']}); hourly=True
    available=[label for label,col in choices.items() if df[col].notna().any()]
    a,b=st.columns([2,1]); xname=a.selectbox('Eje X',available,key='rsi_market_x'); query=b.text_input('Buscar símbolo',key='rsi_market_search').strip().upper(); x=choices[xname]
    if x=='volume_24h' and hourly: st.caption(f'Volumen 24h hasta cierre 1h {date(h["close_ms"])} (puede estar atrasado respecto del RSI).')
    zones=st.multiselect('Zonas',LABELS,default=LABELS,key='rsi_market_zones')
    shown=df[df.zone.isin(zones)&df.symbol.str.contains(query,regex=False)].copy()
    plot=shown.dropna(subset=[x]); log=x in ('quote_volume','volume_24h')
    if log: plot=plot[plot[x]>0]
    st.caption(f'Scatter: {len(plot)}/{len(shown)} activos filtrados con X válido. Eje RSI sin recorte.')
    left,right=st.columns([3,1]); selected=None
    with left:
        fig=go.Figure()
        bounds=[(0,lo),(lo,40),(40,60),(60,hi),(hi,100)]
        for (a,b),color in zip(bounds,COLORS): fig.add_hrect(y0=a,y1=b,fillcolor=color,opacity=.10,line_width=0,layer='below')
        for label,color in zip(LABELS,COLORS):
            part=plot[plot.zone==label]
            fig.add_trace(go.Scatter(x=part[x],y=part[rsi],mode='markers+text',name=f'{label} ({len(part)})',text=[s if z in ('Oversold','Overbought') or s=='BTCUSDT' or query else '' for s,z in zip(part.symbol,part.zone)],textposition='top center',textfont=dict(size=9),customdata=part[['symbol',delta,'price']].values,marker=dict(size=8,color=color,opacity=.85),hovertemplate='%{customdata[0]}<br>RSI: %{y:.2f}<br>X: %{x:.4g}<br>Δ RSI: %{customdata[1]:.2f}<extra></extra>'))
        fig.add_hline(y=m['mean'],line_dash='dash',annotation_text=f'Mean {m["mean"]:.1f}')
        fig.update_layout(height=540,template='plotly_dark',margin=dict(l=15,r=15,t=30,b=35),xaxis_title=xname,yaxis_title=f'RSI {period}',legend=dict(orientation='h',y=1.08),uirevision=f'{tf}-{period}-{x}')
        fig.update_yaxes(range=[0,100],dtick=10); fig.update_xaxes(type='log' if log else 'linear')
        event=st.plotly_chart(fig,use_container_width=True,key='rsi_market_scatter',on_select='rerun',selection_mode='points')
        if event.selection.points:
            candidate=event.selection.points[-1].get('customdata')
            if candidate and candidate[0] in set(df.symbol): selected=candidate[0]
    with right:
        st.markdown('**Strongest**'); st.dataframe(df.nlargest(5,rsi)[['symbol',rsi]].round(2),hide_index=True,use_container_width=True)
        st.markdown('**Weakest**'); st.dataframe(df.nsmallest(5,rsi)[['symbol',rsi]].round(2),hide_index=True,use_container_width=True)
        st.markdown('**Breadth MTF**')
        for t,s in snaps.items():
            if t in active and valid_snapshot(s,t,source,now):
                b=s['metrics'][str(period)]['above50']; st.caption(f'{t} · {number(b,"%")} · {s["metrics"][str(period)]["valid"]}/{s["expected"]}')
                if b is not None: st.progress(b/100)
    st.markdown('### Inspector')
    symbols=sorted(df.symbol.tolist()); opts=symbols
    if watch_selected and selected:
        st.session_state['rsi_market_last_selection']=selected
    if selected and not watch_selected and st.session_state.get('rsi_market_last_selection')!=selected:
        st.session_state['rsi_market_symbol']=selected; st.session_state['rsi_market_last_selection']=selected
    if st.session_state.get('rsi_market_symbol') not in opts: st.session_state['rsi_market_symbol']='BTCUSDT' if 'BTCUSDT' in opts else opts[0]
    symbol=st.selectbox('Activo',opts,key='rsi_market_symbol')
    val=df.loc[df.symbol==symbol].iloc[0]; st.metric(f'{symbol} · RSI {period}',number(val[rsi]),number(val[delta]) if pd.notna(val[delta]) else None)
    try:
        bars=closed_suffix(client.lrange(history_key(symbol,tf),0,-1),symbol,tf,snap['close_ms'])
        if bars:
            f=pd.DataFrame(bars); f['time']=pd.to_datetime(f.timestamp+TF_MS[tf],unit='ms',utc=True); f['rsi']=wilder(f.close.tolist(),period); f=f.tail(120)
            chart=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.68,.32],vertical_spacing=.06)
            chart.add_trace(go.Candlestick(x=f.time,open=f.open,high=f.high,low=f.low,close=f.close,name='Precio'),row=1,col=1)
            chart.add_trace(go.Scatter(x=f.time,y=f.rsi,name='RSI',line=dict(color='#ab8af5')),row=2,col=1)
            for level in (lo,50,hi): chart.add_hline(y=level,line_dash='dot',row=2,col=1)
            chart.update_yaxes(range=[0,100],row=2,col=1); chart.update_layout(height=470,template='plotly_dark',xaxis_rangeslider_visible=False,showlegend=False,margin=dict(l=10,r=10,t=10,b=10)); st.plotly_chart(chart,use_container_width=True,key='rsi_market_inspector')
        else: st.info('Historial del inspector no disponible para el cierre seleccionado.')
    except redis.RedisError as e: st.warning(f'Inspector no disponible: {e}')
    st.markdown('### RSI Multi-Timeframe')
    matrix=pd.DataFrame(index=sorted(df.symbol.unique()))
    for t,s in snaps.items():
        if t in active and valid_snapshot(s,t,source,now): matrix[t]=pd.Series({r['symbol']:r[rsi] for r in s['rows']},dtype=float)
        else: matrix[t]=float('nan')
    for c,t in zip(st.columns(len(TF_MS)),TF_MS):
        v=matrix.at[symbol,t]; c.metric(t,number(v) if pd.notna(v) else '—')
    matrix=matrix.loc[matrix.index.intersection(shown.symbol)].sort_values(tf,ascending=False)
    def color(v): return '' if pd.isna(v) else f'background-color: {COLORS[zone(v,lo,hi)]}; color: #111827'
    styled=matrix.style.format('{:.1f}',na_rep='—').map(color) if hasattr(matrix.style,'map') else matrix.style.format('{:.1f}',na_rep='—').applymap(color)
    st.dataframe(styled,use_container_width=True,height=500)
    with st.expander('Diagnóstico y datos'):
        st.write({'worker':status,'missing':snap['missing'],'rsi_period':period,'insufficient_rsi':snap['received']-m['valid']})
        st.download_button('Descargar snapshot CSV',df.to_csv(index=False).encode(),f'rsi_{tf}_{period}_{snap["close_ms"]}.csv','text/csv',key='rsi_market_export')
    st.caption('RSI reinicializado con el historial contiguo disponible en Redis; pequeñas diferencias frente a series más largas son posibles. No es una señal operativa validada.')
