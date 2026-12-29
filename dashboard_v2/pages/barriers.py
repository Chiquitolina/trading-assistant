import streamlit as st
import plotly.express as px
from components.ui import *
from services.metrics import barriers,sampled_paths
s=setup('Matriz de barreras','Primer cruce simétrico en datos de 1m originales, no ejecución simulada.')
u=universe(s);syms=s.symbols(u)
symbol=st.selectbox('Instrumento',['Panel seleccionado']+syms)
if symbol!='Panel seleccionado':syms=[symbol]
b=barriers(s.read('barriers',[('symbol','in',syms)]))
if b.empty:st.info('Sin referencias elegibles para este instrumento.');st.stop()
metric=st.selectbox('Resultado',['up_first_rate','down_first_rate','ambiguous_rate','neither_rate','upper_hit_rate','lower_hit_rate','mean_first_min'],format_func=lambda s:{'up_first_rate':'UP primero','down_first_rate':'DOWN primero','ambiguous_rate':'Ambiguo','neither_rate':'Ninguna','upper_hit_rate':'Incidencia superior','lower_hit_rate':'Incidencia inferior','mean_first_min':'Tiempo medio primer cruce conocido (min)'}[s])
z=b.pivot(index='barrier_pct',columns='horizon',values=metric)
chart(px.imshow(z,aspect='auto',text_auto='.2f' if metric=='mean_first_min' else '.1%',color_continuous_scale='Teal',labels=dict(x='Horizonte (min)',y='Barrera (%)',color='Minutos' if metric=='mean_first_min' else 'Proporción')))
st.caption('Ambiguo = ambos niveles en la misma primera vela. Incidencias pueden solaparse. Matriz mensual: no hay agregados por día.')
table(b,'barreras')
st.subheader('Muestra horaria · barreras fijas y normalizadas')
h=st.selectbox('Horizonte muestral',[15,60,240])
p=s.read('sample_paths',[('symbol','in',syms),('horizon','=',h)])
if not p.empty:
    a=sampled_paths(p);chart(px.bar(a,x='barrier_type',y='rate',color='order',title='Primer cruce por barrera muestral'));table(a,'barreras_muestra')
