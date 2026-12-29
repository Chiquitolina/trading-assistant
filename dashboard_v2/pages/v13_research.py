import streamlit as st
import plotly.express as px
from components.ui import chart,table
from v13.store import metadata,csv,ROOT,result_root
from pathlib import Path
import json,pandas as pd
st.title('Market Behavior V1.3 · Investigación')
m=metadata()
if not m:st.warning('No hay resultados V1.3.');st.stop()
full=ROOT/'full_results'
if (full/'summary.json').exists() and m['scope']!='full':
 choice=st.radio('Dataset de investigación',['Universo completo · agregados','Piloto · granular'],horizontal=True)
 if choice.startswith('Universo'):
  m=json.loads((full/'summary.json').read_text())
  def csv(name):
   return pd.read_csv(full/(name+'.csv'))
  st.info('Agregados completos verificados. Explorer usa el dataset COIN compacto si está instalado; replay raw usa el piloto hasta configurar los históricos completos en VPS.')
st.caption(f"Alcance: {m['scope']} · {len(m['symbols'])} instrumentos · {m['coin_observations']:,} observaciones COIN (horizontes combinados)")
st.warning('Los datos de contraste incluyen noviembre ya conocido. No son evidencia confirmatoria ni P&L.')
a=csv('conditional');b=csv('matched');inc=csv('incremental')
h=st.radio('Horizonte',[15,60],horizontal=True)
tabs=st.tabs(['Market Flow','Precio','Volatilidad','Breadth / BTC','Información incremental','Cobertura'])
groups=[['Flow quintil superior','Flow Top10','Entrada Top10','Persistencia Top10 4','Aceleración quote60','RVOL >=2','Taker comprador','Taker vendedor'],['ER alta','ER baja'],['Vol alta','Vol baja'],['Breadth alta','Breadth baja','BTC alineado','BTC opuesto']]
for t,names in zip(tabs,groups):
 with t:
  d=a[(a.horizon==h)&a.condition.isin(names+['Baseline'])]
  chart(px.bar(d,x='condition',y='range_pct',color='split',barmode='group',title='Rango futuro medio (%)'))
  chart(px.bar(d,x='condition',y='signed_ret',color='split',barmode='group',title='Retorno firmado (%)'))
  table(d,'v13_'+names[0])
  q=b[(b.horizon==h)&b.condition.isin(names)]
  st.subheader('Diferencias emparejadas e IC descriptivos')
  table(q,'matched_'+names[0])
with tabs[4]:
 st.caption('Ridge entrenada en exploración; evaluación temporal de MAE y R². Mismas filas, sin ajuste de hiperparámetros.')
 d=inc[inc.horizon==h]
 if not d.empty:chart(px.bar(d,x='model',y='mae',color='endpoint',barmode='group',facet_col='endpoint',title='MAE en contraste temporal'))
 table(d,'incremental')
with tabs[5]:
 st.json(m,expanded=False);table(csv('coverage'),'v13_coverage')
