"""Historical RSI market view. Separate from the live auto-refresh fragment."""
import os
import sqlite3
from datetime import datetime, timezone, timedelta
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from engine.live.data.rsi_market_core import TF_MS, PERIODS, metrics
from engine.live.data.rsi_market_replay import DEFAULT_ARCHIVE, open_archive, catalog, closes, exact, matrix_at, history

COLORS=['#16c784','#25bcb8','#899ab3','#f2a044','#f04465']
LABELS=['Oversold','Weak','Neutral','Strong','Overbought']

def dt(ms): return datetime.fromtimestamp(ms/1000,timezone.utc)
def fmt(ms): return dt(ms).strftime('%H:%M UTC')
def num(v): return '—' if v is None or pd.isna(v) else f'{v:.1f}'
def zone(v,lo,hi): return 0 if v<=lo else 4 if v>=hi else 1 if v<40 else 3 if v>=60 else 2

def line_chart(frame,series,title):
    fig=go.Figure()
    for col,label,color in series:
        if col in frame: fig.add_trace(go.Scatter(x=frame.time,y=frame[col],name=label,line=dict(color=color),connectgaps=False))
    fig.update_layout(title=title,height=300,margin=dict(l=12,r=12,t=44,b=12),legend=dict(orientation='h',y=1.13),yaxis=dict(range=[0,100]),hovermode='x unified')
    return fig


def render_replay():
    st.caption('Historical Market Replay · UTC · Snapshots V1 archivados · Solo lectura')
    st.info('Se muestran las revisiones finales guardadas para cada cierre. No es una reconstrucción de qué datos estaban disponibles al milisegundo del cierre ni un backtest.')
    try:
        with open_archive(os.getenv('RSI_MARKET_ARCHIVE',str(DEFAULT_ARCHIVE))) as conn:
            _render(conn)
    except (sqlite3.Error,OSError,ValueError,KeyError,TypeError,EOFError) as exc:
        st.warning(f'Archivo histórico no disponible o inválido: {exc}. Verificá la persistencia de V1 y su ruta. No se generan datos ficticios.')


def _render(conn):
    cats=catalog(conn)
    if not cats:
        st.info('Todavía no hay snapshots archivados.'); return
    a,b,c,d=st.columns(4)
    tf=a.selectbox('Timeframe histórico',[t for t in TF_MS if t in cats],key='rsi_replay_tf')
    period=b.selectbox('Período RSI',PERIODS,index=2,key='rsi_replay_period')
    lo=c.number_input('Sobreventa',1,39,15 if period==6 else 30,key=f'rsi_replay_lo_{period}')
    hi=d.number_input('Sobrecompra',61,99,85 if period==6 else 70,key=f'rsi_replay_hi_{period}')
    info=cats[tf]; first,last=dt(info['first']).date(),dt(info['last']).date()
    st.caption(f'{info["count"]:,} snapshots · Desde {dt(info["first"]):%d/%m/%Y %H:%M} hasta {dt(info["last"]):%d/%m/%Y %H:%M} UTC')
    day=st.date_input('Fecha UTC',value=last,min_value=first,max_value=last,key=f'rsi_replay_day_{tf}_{first}_{last}')
    start=int(datetime.combine(day,datetime.min.time(),tzinfo=timezone.utc).timestamp()*1000)
    options=closes(conn,tf,start,start+86400000)
    if not options:
        st.warning('No hay snapshots en esta fecha para este timeframe.'); return
    key=f'rsi_replay_close_{tf}_{day}'
    if len(options)==1: anchor=options[0]; st.caption(f'Único cierre: {fmt(anchor)}')
    else:
        anchor=st.select_slider('Cierre archivado (UTC)',options=options,value=options[-1],format_func=fmt,key=key)
    snap=exact(conn,tf,anchor)
    if snap is None: st.warning('El cierre ya no está disponible (retención).'); return
    m=metrics(snap['rows'],period,lo,hi); rsi=f'rsi_{period}'; delta=f'delta_{period}'
    st.caption(f'Cierre {dt(anchor):%d/%m/%Y %H:%M UTC} · {m["valid"]}/{snap["expected"]} RSI válidos · {snap["received"]} velas · revisión guardada {dt(snap["generated_ms"]):%H:%M:%S UTC}')
    if m['valid']<snap['expected']: st.warning('Cobertura parcial; denominador de métricas: activos con RSI válido.')
    if not m['valid']: return
    for col,(label,value) in zip(st.columns(5),[('RSI promedio',num(m['mean'])),('Mediana',num(m['median'])),('RSI > 50',num(m['above50'])+'%'),('Sobrecomprados',m['overbought']),('Sobrevendidos',m['oversold'])]): col.metric(label,value)
    df=pd.DataFrame(snap['rows']).dropna(subset=[rsi]).copy()
    df['zone']=df[rsi].map(lambda v:LABELS[zone(v,lo,hi)])
    df['percentile']=df[rsi].rank(pct=True)*100
    choices={'Percentil RSI':'percentile','Volumen cotizado de vela':'quote_volume','Volumen cotizado 24h':'volume_24h','Retorno 1h (%)':'return_1h','Retorno 4h (%)':'return_4h','Retorno 24h (%)':'return_24h','Delta RSI':delta,'ATR %':'atr_pct','Volumen relativo':'relative_volume'}
    choices={k:v for k,v in choices.items() if v in df and df[v].notna().any()}
    a,b=st.columns([2,1]); label=a.selectbox('Eje X histórico',list(choices),key='rsi_replay_x'); query=b.text_input('Filtrar activos',key='rsi_replay_search').strip().upper(); x=choices[label]
    shown=df[df.symbol.str.contains(query,regex=False)]; plotted=shown.dropna(subset=[x]); log=x in ('quote_volume','volume_24h')
    if log: plotted=plotted[plotted[x]>0]
    fig=go.Figure()
    for (l,h),color in zip([(0,lo),(lo,40),(40,60),(60,hi),(hi,100)],COLORS): fig.add_hrect(y0=l,y1=h,fillcolor=color,opacity=.10,line_width=0,layer='below')
    for name,color in zip(LABELS,COLORS):
        p=plotted[plotted.zone==name]; fig.add_trace(go.Scatter(x=p[x],y=p[rsi],text=p.symbol,mode='markers',name=f'{name} ({len(p)})',marker=dict(color=color,size=8),hovertemplate='%{text}<br>RSI: %{y:.2f}<br>X: %{x:.4g}<extra></extra>'))
    fig.add_hline(y=m['mean'],line_dash='dash'); fig.update_layout(height=450,yaxis=dict(range=[0,100],title=f'RSI {period}'),xaxis=dict(title=label,type='log' if log else 'linear'),margin=dict(l=10,r=10,t=15,b=15))
    st.caption(f'Scatter: {len(plotted)}/{len(shown)} activos filtrados con X válido. No se consulta Redis actual para completar datos.')
    st.plotly_chart(fig,use_container_width=True,key='rsi_replay_scatter')
    symbol=st.selectbox('Activo a estudiar',sorted(df.symbol.unique()),index=list(sorted(df.symbol.unique())).index('BTCUSDT') if 'BTCUSDT' in set(df.symbol) else 0,key='rsi_replay_symbol')
    count=st.selectbox('Ventana histórica (velas hasta el cierre seleccionado)',[30,60,120,240],index=2,key='rsi_replay_window')
    records=history(conn,tf,anchor,period,lo,hi,symbol,count)
    frame=pd.DataFrame(records); frame['time']=pd.to_datetime(frame.close_ms,unit='ms',utc=True)
    st.caption(f'{int(frame.available.sum())}/{count} cierres archivados. Los huecos se mantienen sin interpolación.')
    st.plotly_chart(line_chart(frame,[('mean','Media','#a58adb'),('median','Mediana','#899ab3'),('asset_rsi',symbol,'#25bcb8')],'RSI del activo vs mercado'),use_container_width=True,key='rsi_replay_trend')
    st.plotly_chart(line_chart(frame,[('breadth','RSI > 50','#25bcb8'),('overbought','Sobrecomprados %','#f04465'),('oversold','Sobrevendidos %','#16c784'),('coverage','Cobertura RSI %','#899ab3')],'Market Breadth histórico'),use_container_width=True,key='rsi_replay_breadth')
    st.markdown('### Matriz multi-timeframe histórica')
    mat=pd.DataFrame(index=sorted(df.symbol.unique())); mtf=matrix_at(conn,anchor)
    for t,s in mtf.items():
        mat[t]=pd.Series({r['symbol']:r.get(rsi) for r in s['rows']},dtype=float) if s else float('nan')
    st.caption('Cada TF usa su último cierre teórico en o antes del ancla. Si falta ese snapshot, se muestra —; no se arrastran valores anteriores.')
    for col,t in zip(st.columns(len(TF_MS)),TF_MS): col.metric(t,num(mat.at[symbol,t]))
    mat=mat.loc[mat.index.intersection(shown.symbol)].sort_values(tf,ascending=False)
    def color(v): return '' if pd.isna(v) else f'background-color:{COLORS[zone(v,lo,hi)]};color:#111827'
    styled=mat.style.format('{:.1f}',na_rep='—'); styled=styled.map(color) if hasattr(styled,'map') else styled.applymap(color)
    st.dataframe(styled,use_container_width=True,height=450)
    st.download_button('Exportar snapshot CSV',df.to_csv(index=False).encode(),f'rsi_replay_{tf}_{anchor}.csv','text/csv',key='rsi_replay_export')
    st.download_button('Exportar evolución CSV',frame.to_csv(index=False).encode(),f'rsi_replay_history_{tf}_{anchor}.csv','text/csv',key='rsi_replay_export_history')
    st.caption('El archivo V1 no conserva OHLC de cada snapshot; no se dibujan velas históricas a partir de precios de cierre.')
