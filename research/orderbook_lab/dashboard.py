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
st.subheader('Histórico registrado')
files=sorted(ROOT.glob('features-*.jsonl.gz'),reverse=True)
if files:
    f=st.selectbox('Hora UTC',files,format_func=lambda p:p.name)
    if st.button('Cargar histórico'):
        rows=[]
        try:
            with gzip.open(f,'rt') as h:
                for line in h:rows.append(json.loads(line))
        except (EOFError,OSError,ValueError):st.warning('Archivo activo o incompleto; mostrando filas legibles')
        if rows:
            df=pd.DataFrame(rows);df['time']=pd.to_datetime(df.available_ns,unit='ns',utc=True);st.plotly_chart(px.line(df,x='time',y=f'obi_{n}',color='session'));st.plotly_chart(px.line(df,x='time',y='mid',color='session'))
