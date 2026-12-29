import streamlit as st
from components.ui import *
from services.metrics import replay_state,flow_panel
s=setup('Replay causal','Solo barras cerradas y contexto disponible al corte. Sin estadísticas futuras ni predicciones.')
u=universe(s);tz=tz_picker();day=select_day();syms=s.symbols(u)
symbol=st.selectbox('Instrumento',syms,index=syms.index('BTCUSDT') if 'BTCUSDT' in syms else 0)
key='replay_step'
if key not in st.session_state:st.session_state[key]=0
a,b,c=st.columns([1,1,1])
def advance(delta):st.session_state[key]=max(0,min(96,st.session_state[key]+delta))
with a:st.button('← 15 min',on_click=advance,args=(-1,))
with b:st.button('Avanzar 15 min →',on_click=advance,args=(1,))
with c:st.button('Reiniciar',on_click=lambda:st.session_state.update({key:0}))
step=st.slider('Intervalos cerrados desde 00:00 UTC',0,96,key=key)
cutoff,candles,current=replay_state(s,symbol,day,step)
st.metric('Corte de disponibilidad',str(pd.to_datetime(cutoff,unit='ms',utc=True).tz_convert(tz)))
candles_chart(candles,symbol,tz)
if not candles.empty:st.metric('Último cierre revelado',f'{candles.close.iloc[-1]:.9g}')
current=flow_panel(current,syms)
if not current.empty:
    st.subheader('Contexto disponible exactamente al corte')
    c1,c2=st.columns(2);c1.metric('Breadth',f'{current.breadth.iloc[0]:.1%}');c2.metric('Activos elegibles',len(current))
    # No future labels or full-day aggregates may enter replay.
    table(current[['symbol','quote60','ret60','imb60','rank_quote_pct']].sort_values('quote60',ascending=False),'replay_flow')
else:st.info('Sin snapshot Flow elegible exactamente al corte.')
