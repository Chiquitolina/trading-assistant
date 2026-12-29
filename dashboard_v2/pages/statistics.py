import streamlit as st
import plotly.express as px
from components.ui import *
from services.metrics import weighted
s=setup('Explorador estadístico','Cohortes originales, ponderadas por referencias elegibles. Exploratorio; no validación predictiva.')
u=universe(s);h=horizon();syms=s.symbols(u)
d=s.read('cohorts',[('symbol','in',syms),('horizon','=',h)])
a=weighted(d,['cohort','horizon'])
chart(px.bar(a,x='cohort',y=['continuation','reversal'],barmode='group',title='Continuación vs reversión (proporción)'))
chart(px.bar(a,x='cohort',y='signed_ret',title='Retorno medio firmado (%)'))
if u=='COIN' and h==15:
    ci=s.read('crypto_15m_block_ci')
elif u=='Todos':
    ci=s.read('cohort_summary',[('horizon','=',h)])[['cohort','n','signed_ret','lo','hi']].rename(columns={'signed_ret':'mean'})
else:ci=None
if ci is not None:
    ci=ci.assign(upper=lambda x:x.hi-x['mean'],lower=lambda x:x['mean']-x.lo)
    chart(px.scatter(ci,x='cohort',y='mean',error_y='upper',error_y_minus='lower',title='IC descriptivo 95% · bootstrap bloques de 3 días'))
else:st.info('El piloto no guardó intervalos para esta combinación; no se inventan.')
st.caption('Los retornos cero no son continuación ni reversión. IC sin corrección por multiplicidad.')
table(a,'cohortes')
st.subheader('Diagnóstico Flow · universo completo original')
st.caption('Muestra horaria, no transferible directamente al universo filtrado ni a una estrategia.')
table(s.read('flow_diagnostics'),'diagnostico_flow')
