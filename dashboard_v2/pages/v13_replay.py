import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from datetime import date
from components.ui import chart,table
from v13.store import metadata,candles,replay_context
st.title('Replay causal · 1 minuto')
m=metadata()
if not m:st.warning('No hay datos V1.3.');st.stop()
st.caption(f"{m['scope'].upper()} · velas 1m verificadas; contexto con snapshots cada 15m, sin etiquetas futuras.")
s=st.selectbox('Símbolo',m['symbols']);day=st.date_input('Fecha UTC',date(2026,9,2),min_value=date(2026,9,2),max_value=date(2026,11,30)).isoformat()
key='v13_replay_minute'
if key not in st.session_state:st.session_state[key]=0
a,b,c=st.columns(3)
def adv(n):st.session_state[key]=max(0,min(1440,st.session_state[key]+n))
a.button('Anterior 1m',on_click=adv,args=(-1,));b.button('Avanzar 1m',on_click=adv,args=(1,));c.button('Avanzar 15m',on_click=adv,args=(15,))
i=st.slider('Minutos cerrados desde 00:00 UTC',0,1440,key=key)
t=int(pd.Timestamp(day,tz='UTC').timestamp()*1000)+i*60000
st.metric('Corte (Argentina)',str(pd.to_datetime(t,unit='ms',utc=True).tz_convert('America/Argentina/Buenos_Aires')))
d=candles(s,day,t)
if d.empty:st.info('No hay velas cerradas disponibles o falta la partición raw.')
else:
 x=pd.to_datetime(d.available_at,unit='ms',utc=True).dt.tz_convert('America/Argentina/Buenos_Aires')
 f=go.Figure(go.Candlestick(x=x,open=d.open,high=d.high,low=d.low,close=d.close))
 f.update_layout(height=550,xaxis_rangeslider_visible=False,title='OHLC 1m · hora de disponibilidad');chart(f)
 st.metric('Cierre más reciente',f'{d.close.iloc[-1]:.9g}')
# At a non-quarter-hour cutoff display only latest fixed snapshot <= cutoff, labelled.
q=t//900000*900000
f=replay_context(q)
if not f.empty:
 st.caption(f"Snapshot causal COIN {pd.to_datetime(q,unit='ms',utc=True)} · antigüedad {(t-q)//60000} min")
 table(f,'v13_replay_context')
else:st.caption('No hay contexto elegible para ese cierre.')
