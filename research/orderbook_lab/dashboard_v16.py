import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from research.orderbook_lab.visual_replay import rows,reconstruct
st.set_page_config(page_title='QUANT ORDER BOOK V1.6',layout='wide')
st.title('QUANT ORDER BOOK · Visual Intelligence V1.6')
root=Path('reports/orderbook_lab/BTCUSDT'); files=sorted(root.glob('raw-*.jsonl.gz'))
if not files:st.warning('Sin históricos L2');st.stop()
latest=root/'latest.json'
try:
    import json
    q=json.loads(latest.read_text());obi=q.get('obi_20');st.metric('OBI 20 · último registro',f'{obi:+.3f}' if obi is not None else 'N/D');st.caption(f"Estado: {q.get('status')} · timestamp UTC: {pd.to_datetime(q.get('available_ns'),unit='ns',utc=True)}")
except Exception:pass
f=st.selectbox('Hora UTC',files,index=len(files)-1,format_func=lambda x:x.name)
hour=pd.Timestamp.strptime if False else pd.to_datetime(f.name[4:15],format='%Y%m%d-%H',utc=True)
events=Path('reports/orderbook_research_v15/events.csv');ev=pd.read_csv(events) if events.exists() else pd.DataFrame()
minute=st.slider('Minuto inicial',0,59,0);duration=st.selectbox('Ventana (min)',[2,5,10],index=1);step=st.selectbox('Resolución (s)',[1,5,15,60]);bin_usd=st.selectbox('Agrupación de precios (USD)',[1,2,5,10],index=1)
start=int((hour+pd.Timedelta(minutes=minute)).value)
if not ev.empty:
    selected=st.selectbox('Centrar evento V1.5 (opcional)',[-1]+list(ev.index),format_func=lambda i:'Ventana manual' if i==-1 else f"{pd.to_datetime(ev.loc[i,'signal_ns'],unit='ns',utc=True)} {ev.loc[i,'family']}")
    if selected!=-1:start=int(ev.loc[selected,'signal_ns'])-duration*30*10**9
end=start+duration*60*10**9
if st.button('Reconstruir ventana'):
    # Replay from earliest retained snapshot; bounded output, no CSV materialization.
    chosen=[p for p in files if pd.to_datetime(p.name[4:15],format='%Y%m%d-%H',utc=True).value<=end]
    tr=[p.with_name(p.name.replace('raw-','trades-')) for p in chosen]
    with st.spinner('Reconstruyendo L2...'):
        st.session_state['v16_result']=(reconstruct(rows(chosen),rows(tr),start,end,step,bin_usd),step,start,end)
if 'v16_result' not in st.session_state:st.stop()
(frames,tape,metrics,gaps),step,start,end=st.session_state['v16_result']
if not frames:st.warning('No hay libro reconstruible en esta ventana');st.stop()
x=pd.to_datetime([f[0] for f in frames],unit='ns',utc=True);prices=sorted(set().union(*(f[2].keys() for f in frames)));z=np.full((len(prices),len(frames)),np.nan);idx={p:i for i,p in enumerate(prices)}
for j,(_,_,levels) in enumerate(frames):
    for p,q in levels.items():z[idx[p],j]=q
fig=go.Figure(go.Heatmap(x=x,y=prices,z=z,colorscale='Turbo',colorbar=dict(title='BTC'),hoverongaps=False));fig.add_scatter(x=x,y=[f[1] for f in frames],name='Mid',line=dict(color='white',width=1.5));
if not ev.empty:
    e=ev[(ev.signal_ns>=start)&(ev.signal_ns<=end)]
    for r in e.itertuples():fig.add_vline(x=int(r.signal_ns/1e6),line_dash='dot',line_color='red' if r.side<0 else 'green')
fig.update_layout(template='plotly_dark',height=520,title='Liquidez visible por precio · muestras L2');st.plotly_chart(fig,use_container_width=True)
if not tape.empty:
    tape=tape.copy();tape.index=pd.to_datetime(tape.ns,unit='ns',utc=True);ohlc=tape.price.resample(f'{step}s',label='right',closed='right').ohlc().dropna();fig=go.Figure(go.Candlestick(x=ohlc.index,open=ohlc.open,high=ohlc.high,low=ohlc.low,close=ohlc.close));fig.update_layout(template='plotly_dark',height=330,xaxis_rangeslider_visible=False);st.plotly_chart(fig,use_container_width=True)
    st.line_chart(tape.delta.cumsum().rename('CVD observado (BTC)'));st.bar_chart(tape.delta.resample(f'{step}s').sum().rename('Delta BTC'))
if metrics:
    m=pd.DataFrame.from_dict(metrics,orient='index',columns=['bid_add','bid_remove','bid_refill','ask_add','ask_remove','ask_refill']).sort_index();m.index=pd.to_datetime(m.index,unit='ns',utc=True);st.line_chart(m[['bid_add','bid_remove','ask_add','ask_remove']]);st.line_chart(m[['bid_refill','ask_refill']])
st.caption(f'Muestras: {len(frames)} · marcas de discontinuidad observadas: {sum(start<=g<=end for g in gaps)}. Refill proxy con crédito de ejecución consumible; no prueba de absorción. Archivos activos pueden estar incompletos. Marcadores V1.5 sin recalcular.')
