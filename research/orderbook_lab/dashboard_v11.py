import streamlit as st,json,time,gzip,os
from pathlib import Path
import pandas as pd
import plotly.express as px
ROOT=Path(os.environ.get('ORDERBOOK_DATA','reports/orderbook_lab/BTCUSDT'))
st.set_page_config(page_title='Quant Order Book',layout='wide');st.title('QUANT ORDER BOOK · BTCUSDT');st.caption('Binance Futures · L2 · Research only')
n=st.radio('Profundidad',[5,10,20,50],index=2,horizontal=True)
@st.fragment(run_every=1)
def live():
    try:r=json.loads((ROOT/'latest.json').read_text())
    except (OSError,ValueError):st.info('Esperando colector');return
    age=(time.time_ns()-r['available_ns'])/1e9
    if r.get('status')!='live' or age>3:st.warning(f"Sin datos frescos: {r.get('status')} · {age:.1f}s");return
    b,a,o=r[f'bid_{n}'],r[f'ask_{n}'],r[f'obi_{n}'];c,d=st.columns(2);c.metric('Bid liquidity · BTC',f'{b:,.3f}');d.metric('Ask liquidity · BTC',f'{a:,.3f}')
    if o is None:st.warning('Profundidad insuficiente');return
    pct=100*b/(a+b);st.markdown(f'<div style="height:18px;border-radius:6px;background:linear-gradient(to right,#16a34a {pct}%,#dc2626 {pct}%);"></div>',unsafe_allow_html=True)
    st.metric('Order Book Imbalance',f'{o:+.3f}');st.markdown(f'<div style="position:relative;height:16px;background:linear-gradient(to right,#991b1b 50%,#166534 50%);border-radius:6px"><div style="position:absolute;left:{(o+1)*50}%;top:-4px;width:24px;height:24px;background:white;border-radius:50%;transform:translateX(-50%)"></div></div>',unsafe_allow_html=True);st.caption('−1 vendedor · 0 equilibrio · +1 comprador')
    c,d,e=st.columns(3);c.metric('Mid',r['mid']);d.metric('Microprice',r['microprice']);e.metric('Spread bps',f"{r['spread_bps']:.3f}")
    st.caption('Liquidez pendiente, no señal validada. Edad: %.2fs'%age)
live()
from research.orderbook_lab.dynamic import read_rows,features,flow
import plotly.graph_objects as go
from plotly.subplots import make_subplots
st.subheader('V1.1 · Dynamic Imbalance / Historical Replay')
files=sorted(ROOT.glob('features-*.jsonl.gz'),reverse=True)
if not files: st.stop()
f=st.selectbox('Hora UTC',files,format_func=lambda p:p.name)
res=st.selectbox('Resolución',['100ms','500ms','1s','3s','5s','10s','15s','30s','60s'],index=2)
minutes=st.slider('Últimos minutos registrados de la hora',1,60,10)
if st.button('Cargar / actualizar histórico'):
    rows,w=read_rows([f]); tr,wt=read_rows([ROOT/f.name.replace('features-','trades-')]);st.session_state['ob_data']=(str(f),rows,tr,w+wt)
if 'ob_data' not in st.session_state:st.stop()
key,rows,tr,w=st.session_state['ob_data']
if key!=str(f):st.info('Cargá la hora seleccionada');st.stop()
if w:st.warning('Lectura parcial posible (gzip activo o error): '+ '; '.join(w[:5]))
d=features(rows,res,n); t=flow(tr,res)
if d.empty:st.info('Sin muestras');st.stop()
end=d.index.max();start=end-pd.Timedelta(minutes=minutes);d=d.loc[start:end]
if not t.empty:t=t.loc[start:end]
fig=make_subplots(rows=6,cols=1,shared_xaxes=True,vertical_spacing=.025,subplot_titles=['Precio ejecutado / mid','OBI por profundidad','Liquidez BTC','Velocidad y aceleración OBI','Delta agresivo BTC','CVD por segmento'])
for s,g in d.groupby('segment'):
    fig.add_trace(go.Scatter(x=g.index,y=g.mid,name='Mid',showlegend=False),row=1,col=1)
    for k in [5,10,20,50]:fig.add_trace(go.Scatter(x=g.index,y=g[f'obi_{k}'],name=f'OBI {k}',legendgroup=str(k),showlegend=bool(s==d.segment.iloc[0])),row=2,col=1)
    for col in [f'bid_{n}',f'ask_{n}']:fig.add_trace(go.Scatter(x=g.index,y=g[col],name=col,showlegend=bool(s==d.segment.iloc[0])),row=3,col=1)
    for col in ['velocity','acceleration']:fig.add_trace(go.Scatter(x=g.index,y=g[col],name=col,showlegend=bool(s==d.segment.iloc[0])),row=4,col=1)
if not t.empty:
    for s,g in t.groupby('segment'):
        fig.add_trace(go.Candlestick(x=g.index,open=g.open,high=g.high,low=g.low,close=g.close,name='Trades',showlegend=False),row=1,col=1)
        fig.add_trace(go.Bar(x=g.index,y=g.delta,marker_color=['#16a34a' if x>=0 else '#dc2626' for x in g.delta],showlegend=False),row=5,col=1)
        fig.add_trace(go.Scatter(x=g.index,y=g.cvd,showlegend=False),row=6,col=1)
fig.update_layout(height=1150,xaxis_rangeslider_visible=False,template='plotly_dark');st.plotly_chart(fig,use_container_width=True)
st.caption('Buckets cerrados por tiempo de disponibilidad L2 / recepción trades. Sin relleno de huecos. CVD reinicia por discontinuidad; no representa CVD global.')
st.subheader('Latencia · muestras originales (no agregadas)')
rr=pd.DataFrame([r for r in rows if r.get('status')=='live']); rr=rr[(rr.available_ns>=start.value)&(rr.available_ns<=end.value)]
if not rr.empty:
    latency=pd.DataFrame({'Recepción':(rr.recv_ns-rr.event_ms*1000000)/1e6,'Proceso':(rr.available_ns-rr.recv_ns)/1e6,'Total':(rr.available_ns-rr.event_ms*1000000)/1e6});st.dataframe(latency.quantile([.5,.95,.99,1]).rename(index={.5:'p50',.95:'p95',.99:'p99',1:'max'}));st.caption(f'{len(rr)} muestras · {rr.session.nunique()} sesiones · {(latency.Recepción<0).sum()} negativas')
st.subheader('Eventos dinámicos')
st.dataframe(d[[f'obi_{n}','velocity','acceleration','persistence_s','flip','bid_change','ask_change']].tail(200));st.caption('Cambios de profundidad agregada: no distinguen cancelaciones, ejecuciones ni cambios de nivel. Persistencia = duración observada del signo, no señal validada.')
