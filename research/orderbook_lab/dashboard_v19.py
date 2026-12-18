import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import pandas as pd
import numpy as np
import streamlit as st
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from research.orderbook_lab.visual_replay import rows,reconstruct
from research.orderbook_lab.structure import track
from research.orderbook_lab.interaction import detect
st.set_page_config(page_title='QUANT ORDER BOOK V1.9',layout='wide')
st.title('QUANT ORDER BOOK · Microstructure Event Explorer V1.9')
root=Path('reports/orderbook_lab/BTCUSDT'); files=sorted(root.glob('raw-*.jsonl.gz'))
if not files: st.warning('Sin históricos'); st.stop()
def hour(p): return pd.to_datetime(p.name[4:15],format='%Y%m%d-%H',utc=True)
def utc(ns): return pd.to_datetime(ns,unit='ns',utc=True).tz_localize(None)
f=st.selectbox('Hora UTC',files,index=len(files)-1,format_func=lambda p:p.name)
a,b,c,d=st.columns(4)
minute=a.slider('Minuto inicial',0,59,0); duration=b.selectbox('Ventana minutos',[2,5,10],index=1); step=c.selectbox('Velas / muestra segundos',[1,5,15,60]); bin_usd=d.selectbox('Bin USD',[1,2,5,10],index=1)
start=int((hour(f)+pd.Timedelta(minutes=minute)).value); end=start+duration*60*10**9
if st.button('Reconstruir ventana'):
    chosen=[p for p in files if hour(p).value<=end]
    tr=[p.with_name(p.name.replace('raw-','trades-')) for p in chosen]
    with st.spinner('Reconstruyendo L2...'):
        st.session_state['v18']=(reconstruct(rows(chosen),rows(tr),start,end,1,bin_usd),start,end,bin_usd)
if 'v18' not in st.session_state: st.stop()
(frames,tape,metrics,gaps),start,end,bin_usd=st.session_state['v18']
if not frames: st.warning('Sin libro reconstruible'); st.stop()
last=min(end,frames[-1][0]); span=max(0,int((last-start)//10**9))
replay=st.checkbox('Replay manual: ocultar futuro')
cut=start+st.slider('Segundos transcurridos',0,max(1,span),0)*10**9 if replay else last
frames=[f for f in frames if f[0]<=cut]; tape=tape[tape.ns<=cut].copy()
m=pd.DataFrame.from_dict({k:v for k,v in metrics.items() if k<=cut},orient='index',columns=['bid_add','bid_remove','bid_refill','ask_add','ask_remove','ask_refill']).sort_index()
if not frames: st.info('Avanzá el replay hasta la primera muestra'); st.stop()
x=utc([f[0] for f in frames]); prices=sorted(set().union(*(f[2].keys() for f in frames))); z=np.full((len(prices),len(frames)),np.nan); idx={p:i for i,p in enumerate(prices)}
for j,(_,_,levels) in enumerate(frames):
    for p,q in levels.items(): z[idx[p],j]=q
fig=make_subplots(rows=4,cols=1,shared_xaxes=True,vertical_spacing=.035,row_heights=[.55,.15,.15,.15],subplot_titles=['Liquidez visible + precio + ejecuciones','CVD observado (BTC)','Delta ejecutado (BTC)','Refill estimado (BTC)'])
fig.add_trace(go.Heatmap(x=x,y=prices,z=z,colorscale='Turbo',colorbar=dict(title='BTC',len=.45,y=.76),hoverongaps=False),row=1,col=1)
fig.add_trace(go.Scatter(x=x,y=[f[1] for f in frames],name='Mid',line=dict(color='white',width=1)),row=1,col=1)
if not tape.empty:
    tape.index=utc(tape.ns.to_numpy()); o=tape.price.resample(f'{step}s',label='right',closed='right').ohlc().dropna(); o=o[o.index<=utc(cut)]
    fig.add_trace(go.Candlestick(x=o.index,open=o.open,high=o.high,low=o.low,close=o.close,name='Velas'),row=1,col=1)
    tape['second']=tape.index.floor('s')+pd.Timedelta(seconds=1); tape['side']=np.where(tape.delta>0,'BUY','SELL'); tape['qty']=tape.delta.abs(); tape['bucket']=(tape.price/bin_usd).round()*bin_usd
    agg=tape.groupby(['second','side','bucket'],as_index=False).qty.sum(); agg=agg[agg.second<=utc(cut)]
    threshold=st.number_input('Burbuja mínima BTC (volumen por segundo y bin)',min_value=.01,value=.5,step=.1)
    for side,color in [('BUY','#22c55e'),('SELL','#ef4444')]:
        a=agg[(agg.side==side)&(agg.qty>=threshold)]; fig.add_trace(go.Scatter(x=a.second,y=a.bucket,mode='markers',name=side,customdata=a.qty,hovertemplate='%{x} UTC<br>Precio agrupado %{y}<br>%{customdata:.3f} BTC<extra></extra>',marker=dict(size=np.clip(5*np.sqrt(a.qty),4,35),color=color,opacity=.65)),row=1,col=1)
    fig.add_trace(go.Scatter(x=tape.index,y=tape.delta.cumsum(),name='CVD'),row=2,col=1)
    delta=tape.delta.resample('1s',label='right',closed='right').sum(); delta=delta[delta.index<=utc(cut)]; fig.add_trace(go.Bar(x=delta.index,y=delta,name='Delta',marker_color=np.where(delta>=0,'#22c55e','#ef4444')),row=3,col=1)
if not m.empty:
    m.index=utc(m.index.to_numpy());
    for col,color in [('bid_refill','#22c55e'),('ask_refill','#ef4444')]: fig.add_trace(go.Scatter(x=m.index,y=m[col],name=col,line=dict(color=color)),row=4,col=1)
    ranking=m[['bid_refill','ask_refill']].stack().sort_values(ascending=False); ranking=ranking[ranking>0].head(30)
    if len(ranking):
        sel=st.selectbox('Inspeccionar pico de refill (ranking retrospectivo)',[None]+list(ranking.index),format_func=lambda k:'Sin selección' if k is None else f'{k[0]} UTC | {k[1]} | {ranking.loc[k]:.3f} BTC')
        if sel is not None: fig.add_vline(x=sel[0].to_pydatetime(),line_color='yellow',line_dash='dot')
for g in gaps:
    if start<=g<=cut: fig.add_vline(x=utc(g).to_pydatetime(),line_color='orange',opacity=.35)
min_qty=st.number_input('Pared: mínimo BTC por bin',min_value=1.,value=10.)
min_age=st.number_input('Persistencia mínima segundos',min_value=1.,value=10.)
structures,events=track(frames,tape.reset_index(drop=True),gaps,bin_usd,min_qty,min_age)
if not structures.empty:
    for side,color in [('bid','#22c55e'),('ask','#f97316')]:
        a=structures[structures.side==side]
        fig.add_trace(go.Scattergl(x=utc(a.ns.to_numpy()),y=a.price,mode='markers',name='Pared '+side,marker=dict(size=4,color=color),customdata=a[['age','qty','executed','refill']].to_numpy(),hovertemplate='Edad %{customdata[0]:.1f}s | BTC %{customdata[1]:.2f}<br>Ejecutado %{customdata[2]:.2f} | Refill proxy %{customdata[3]:.2f}<extra></extra>'),row=1,col=1)
if not events.empty:
    a=events[events.stage==3]
    fig.add_trace(go.Scatter(x=utc(a.ns.to_numpy()),y=a.price,mode='markers',name='Reposición candidata',marker=dict(symbol='diamond',size=12,color='yellow')),row=1,col=1)
interactions=detect(frames,tape.reset_index(drop=True),gaps,bin_usd,min_qty,min_age)
for stage,color in [('TOUCH','#e2e8f0'),('ABSORPTION_PROXY','#facc15'),('BREAK_PROXY','#f97316'),('RETEST','#a78bfa')]:
    a=interactions[interactions.stage==stage]
    fig.add_trace(go.Scatter(x=utc(a.signal_ns.to_numpy()),y=a.price,mode='markers',name=stage,marker=dict(size=10,symbol='diamond',color=color)),row=1,col=1)
fig.update_layout(template='plotly_dark',height=1000,hovermode='x unified',xaxis_rangeslider_visible=False,legend=dict(orientation='h')); fig.update_xaxes(rangeslider_visible=False); fig.update_xaxes(title_text='UTC',row=4,col=1)
st.plotly_chart(fig,use_container_width=True)
if not m.empty:
    st.subheader('Cambios agregados de liquidez'); st.dataframe(m.tail(60),use_container_width=True)
level=st.selectbox('Inspeccionar bin de precio USD',prices,index=len(prices)//2)
st.line_chart(pd.Series(z[idx[level]],index=x,name='Liquidez visible BTC'))
st.caption('UTC en todos los ejes Plotly. Refill proxy, no prueba de absorción. Burbujas agrupadas por precio y segundo de recepción. CVD observado, no corregido por gaps. Replay visual manual, no simulador de ejecución. Archivos activos pueden estar incompletos.')

st.subheader("Eventos estructurales (1 persistencia, 2 ejecución, 3 reposición proxy)")
if not events.empty:
    events["UTC"]=utc(events.ns.to_numpy());st.dataframe(events,use_container_width=True)
if not structures.empty:
    st.subheader("Niveles activos al final del replay");st.dataframe(structures[structures.ns==frames[-1][0]].sort_values("age",ascending=False),use_container_width=True)
st.caption("Persistencia de bins muestreados, no órdenes individuales. Refill por cambio neto y ejecución en mismo intervalo, no atribución exacta. Umbrales exploratorios.")

st.subheader("Interacciones V1.9")
st.dataframe(interactions[interactions.stage.isin(["TOUCH","ABSORPTION_PROXY","REACTION","BREAK_PROXY","RETEST"])],use_container_width=True)
