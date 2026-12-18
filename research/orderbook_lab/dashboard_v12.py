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
from research.orderbook_lab.pressure import pressure,WINDOWS
import plotly.graph_objects as go
from plotly.subplots import make_subplots
st.subheader('V1.2 · Pressure & Event Discovery')
mode=st.radio('Modo',['LIVE','REPLAY'],horizontal=True)
files=sorted(ROOT.glob('features-*.jsonl.gz'),reverse=True)
if not files:st.stop()
f=st.selectbox('Hora UTC',files,format_func=lambda p:p.name) if mode=='REPLAY' else files[0]
res=st.selectbox('Resolución',['100ms','500ms','1s','3s','5s'],index=2)
w=st.selectbox('Ventana de presión (s)',WINDOWS,index=2)
minutes=st.slider('Minutos visibles',1,30,3)
if pd.Timedelta(res).total_seconds()>=w:st.warning('Elegí una resolución menor que la ventana');st.stop()
@st.fragment(run_every=3 if mode=='LIVE' else None)
def charts():
    if mode=='REPLAY' and not st.button('Cargar / actualizar histórico'):return
    paths=sorted(ROOT.glob('features-*.jsonl.gz'))[-2:] if mode=='LIVE' else [f]
    rows,wr=read_rows(paths);tr,wt=read_rows([ROOT/p.name.replace('features-','trades-') for p in paths]);d=features(rows,res,n);t=flow(tr,res)
    if d.empty:st.info('Sin datos');return
    end=d.index.max();start=end-pd.Timedelta(minutes=minutes);warm=start-pd.Timedelta(seconds=180)
    d=d.loc[warm:end];t=t.loc[warm:end] if not t.empty else t
    d=pressure(d,t,n,res,w).loc[start:end]
    if d.empty:return
    if not t.empty:t=t.loc[start:end]
    c1,c2,c3=st.columns(3);c1.metric('Presión media',f'{d.pressure.iloc[-1]:+.3f}');c2.metric('Consenso',f'{d.consensus.iloc[-1]:+.2f}');c3.metric('Retraso L2 vs trades',f'{(end-t.index.max()).total_seconds():.1f}s' if not t.empty else 'Sin trades')
    if wr or wt:st.caption('Lectura parcial o error gzip: '+ '; '.join((wr+wt)[:4]))
    fig=make_subplots(rows=6,cols=1,shared_xaxes=True,vertical_spacing=.035,subplot_titles=['Mid / eventos','OBI y presión causal','Consenso profundidades','Delta móvil BTC','Delta ejecutado','CVD por segmento'])
    colors={'pressure_long':'#22c55e','pressure_short':'#ef4444','divergence_long':'#38bdf8','divergence_short':'#f59e0b','aggression_buy_flat':'#a78bfa','aggression_sell_flat':'#ec4899'}
    for s,g in d.groupby('segment'):
        first=bool(s==d.segment.iloc[0]);fig.add_trace(go.Scatter(x=g.index,y=g.mid,name='Mid',showlegend=first),row=1,col=1)
        for col in [f'obi_{n}','pressure',f'ema_{w}']:fig.add_trace(go.Scatter(x=g.index,y=g[col],name=col,showlegend=first),row=2,col=1)
        for col,row in [('consensus',3),('delta_window',4)]:fig.add_trace(go.Scatter(x=g.index,y=g[col],name=col,showlegend=first),row=row,col=1)
        for name,color in colors.items():
            e=g[g[name]];fig.add_trace(go.Scatter(x=e.index,y=e.mid,mode='markers',marker=dict(color=color,size=8),name=name,showlegend=first),row=1,col=1)
    if not t.empty:
        for _,g in t.groupby('segment'):
            fig.add_trace(go.Bar(x=g.index,y=g.delta,marker_color=['#16a34a' if x>=0 else '#dc2626' for x in g.delta],showlegend=False),row=5,col=1);fig.add_trace(go.Scatter(x=g.index,y=g.cvd,showlegend=False),row=6,col=1)
    fig.update_layout(height=1050,template='plotly_dark',uirevision='pressure');st.plotly_chart(fig,use_container_width=True)
    st.caption('Eventos exploratorios, no señales validadas. Delta ausente fuera de cobertura observada; cero en bins internos sin trades. Umbrales iniciales: OBI medio ±0.4, persistencia 80%, consenso ±0.5; agresión ±2 BTC y movimiento ≤1 bps.')
    st.dataframe(d.loc[d[list(colors)].any(axis=1),['mid','pressure','consensus','delta_window',*colors]].tail(100))
    st.dataframe(d[['rx_ms','proc_ms','total_ms']].quantile([.5,.95,.99,1]))
charts()
