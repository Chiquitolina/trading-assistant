import streamlit as st
import plotly.express as px
from components.ui import *
from services.metrics import flow_panel,weighted
s=setup('Inspector diario','Jornada UTC; series de actividad observada y resultados retrospectivos separados.')
u=universe(s);tz=tz_picker();day=select_day();h=horizon();syms=s.symbols(u)
d=s.read('daily',[('day','=',day),('horizon','=',h),('symbol','in',syms)])
if d.empty:st.warning('Sin datos para la selección.');st.stop()
metrics_row(weighted(d,['day']).iloc[0])
st.subheader('Contexto BTC (independiente del universo)')
candles_chart(s.candles('BTCUSDT',day),'BTCUSDT',tz)
f=flow_panel(s.flow(day),syms)
if not f.empty:
    t=f.drop_duplicates('time').sort_values('time').copy();t['hora']=display_time(t.time,tz)
    a,b=st.columns(2)
    with a:chart(px.line(t,x='hora',y='breadth',title='Breadth: proporción ret60 > 0'))
    with b:chart(px.line(t,x='hora',y='dispersion',title='Dispersión transversal ret60 (%)'))
    st.caption('Ranking por quote móvil 60m. No inflow neto; la suma de ventanas solapadas no es volumen diario.')
    time=st.selectbox('Cierre disponible para ranking',sorted(f.time.unique()),format_func=lambda v:str(pd.to_datetime(v,unit='ms',utc=True).tz_convert(tz)))
    table(f[f.time==time].sort_values('quote60',ascending=False)[['symbol','quote60','ret60','imb60','rank_quote_pct','panel_n']],'flow')
st.subheader('Comportamiento posterior por activo')
chart(px.histogram(d,x='mean_ret',nbins=25,title='Distribución transversal de retornos medios por activo'))
table(d.sort_values('mean_range',ascending=False),'activos_dia')
