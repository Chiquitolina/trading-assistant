import streamlit as st
import pandas as pd
import plotly.express as px
from components.ui import chart, table
from v13.store import metadata,explore,explore_compact,compact_available,CONDITION_SQL,csv,ROOT
import json
st.title('Conditional Behavior Explorer · V1.3')
m=metadata()
if not m:st.warning('Ejecutá el pipeline V1.3 antes de consultar.');st.stop()
mode='native'
if compact_available() and m['scope']!='full':
 dataset=st.radio('Dataset',['Universo completo COIN','Piloto COIN'],horizontal=True)
 if dataset=='Universo completo COIN':
  mode='compact';m=json.loads((ROOT/'full_results'/'summary.json').read_text())
st.caption(f"{m['scope'].upper()} · {len(m['symbols'])} instrumentos del estudio · {m['first']} a {m['last']} UTC")
if m['scope']!='full':st.warning('Panel piloto: ranking relativo a este panel, no al universo completo.')
st.info('Exploración y contraste temporal separados. Sin señales, costes ni validación de estrategia.')
split=st.radio('Período',['explore','check'],format_func=lambda x:'Exploración' if x=='explore' else 'Contraste temporal',horizontal=True)
h=st.selectbox('Horizonte futuro',[15,60])
c=st.multiselect('Condiciones simultáneas (AND)',list(CONDITION_SQL)[1:],default=['Flow quintil superior'])
symbol=st.selectbox('Símbolo',['Panel COIN']+m.get('coin_symbols',m.get('eligible_symbols',m['symbols'])))
sy=None if symbol=='Panel COIN' else symbol
if st.button('Consultar',type='primary') or 'v13_query' not in st.session_state or len(st.session_state.v13_query)!=5 or st.session_state.v13_query[0]!=mode:
 st.session_state.v13_query=(mode,split,h,tuple(c),sy)
elif st.session_state.v13_query!=(mode,split,h,tuple(c),sy):st.caption('Cambios pendientes: pulsá Consultar.')
md,sp,hh,cc,ss=st.session_state.v13_query
fn=explore_compact if md=='compact' else explore
a=fn(sp,hh,cc,ss);b=fn(sp,hh,[],ss)
if a.empty:st.warning('Sin referencias para la consulta.');st.stop()
def w(d,k):return (d[k]*d.n).sum()/d.n.sum() if d.n.sum() else float('nan')
cols=st.columns(4)
for box,k,label,format_,scale in zip(cols,['range_pct','signed_ret','continuation','reversal'],['Rango medio','Retorno firmado','Continuación','Reversión'],['.3f','.4f','.2f','.2f'],[1,1,100,100]):
 with box:st.metric(label,f'{w(a,k)*scale:{format_}}%',f'{(w(a,k)-w(b,k))*scale:+.3f} pp vs base')
st.caption(f'{a.n.sum():,} referencias; baseline {b.n.sum():,}. Diferencias descriptivas no ajustadas en consulta libre.')
st.write(' / '.join(cc) or 'Baseline')
d=pd.concat([a.assign(grupo='Condición'),b.assign(grupo='Baseline')])
chart(px.line(d,x='day',y='range_pct',color='grupo',title='Rango medio diario (%)'))
chart(px.line(d,x='day',y='signed_ret',color='grupo',title='Retorno firmado diario (%)'))
table(a,'v13_consulta')
if len(cc)==1 and ss is None:
 q=pd.read_csv(ROOT/'full_results'/'matched.csv') if md=='compact' else csv('matched');q=q[(q.split==sp)&(q.horizon==hh)&(q.condition==cc[0])]
 st.subheader('Control emparejado predefinido · día, vol y retorno previo')
 table(q,'v13_control')
else:st.caption('El control predefinido solo corresponde a una condición y al panel completo. No se aplica al filtro libre.')
