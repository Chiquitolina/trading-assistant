import streamlit as st
import plotly.express as px
from components.ui import *
from services.metrics import weighted
s=setup('Inspector por activo','Velas de 15m archivadas, estadísticas originales por horizonte y muestra horaria.')
u=universe(s);tz=tz_picker();syms=s.symbols(u)
symbol=st.selectbox('Instrumento',syms,index=syms.index('BTCUSDT') if 'BTCUSDT' in syms else 0);day=select_day()
c=s.candles(symbol,day);candles_chart(c,symbol,tz)
d=s.read('daily',[('symbol','=',symbol),('day','=',day)])
if not d.empty:
    st.subheader('Resultados retrospectivos del día UTC')
    metrics_row(d[d.horizon==15].iloc[0]);table(d,'activo_dia')
    chart(px.line(d,x='horizon',y=['mean_up','mean_down'],markers=True,title='Excursión media superior e inferior (%)'))
else:st.info('No hay referencias elegibles para este instrumento y día; las barras pueden existir sin transacciones.')
st.subheader('Muestra de trayectorias horarias (no todas las referencias)')
start=int(pd.Timestamp(day,tz='UTC').timestamp()*1000)
p=s.read('sample_paths',[('symbol','=',symbol),('available_at','>',start),('available_at','<=',start+86400000),('horizon','=',h:=st.selectbox('Horizonte muestral',[15,60,240]))])
if not p.empty:
    p['hora']=display_time(p.available_at,tz);table(p,'trayectorias')
else:st.info('Sin referencias horarias elegibles para esa selección.')
