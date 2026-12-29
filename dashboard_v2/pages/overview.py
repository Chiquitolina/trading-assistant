import streamlit as st
import plotly.express as px
from components.ui import setup,universe,metrics_row,chart,table
from services.metrics import weighted
s=setup('Market Observatory','QUANT 2.0 / Foundation · Binance USD-M · noviembre 2026')
u=universe(s); syms=s.symbols(u)
d=s.read('daily',[('symbol','in',syms)])
a=weighted(d,['horizon'])
metrics_row(a[a.horizon==15].iloc[0])
st.caption(f'{len(syms)} archivos verificados / {d.symbol.nunique()} instrumentos con referencias elegibles · panel muestral · observaciones solapadas, no trades.')
l,r=st.columns(2)
with l: chart(px.line(a,x='horizon',y='mean_range',markers=True,title='Rango futuro medio (%)'))
with r: chart(px.line(a,x='horizon',y='mean_eff',markers=True,title='Eficiencia media (0–1)'))
st.subheader('Distribución direccional por horizonte')
chart(px.line(a,x='horizon',y='mean_ret',markers=True,labels={'mean_ret':'Retorno (%)'},title='Retorno futuro medio'))
table(a,'horizontes')
