from pathlib import Path
import json
import pandas as pd
import duckdb
import plotly.express as px
import streamlit as st
ROOT=Path(__file__).resolve().parents[1]/'v14'
OUT=ROOT/'results'
st.title("V1.4.0 · Validación temporal")
st.caption("Market Behavior Lab · Diciembre 2026 · Sin estrategias ni parámetros operativos")
if not (OUT/'summary.json').exists():
    st.warning("Resultados no generados. Consultá README_V1_4.md.");st.stop()
@st.cache_data
def load(name):return pd.read_csv(OUT/(name+'.csv'))
meta=json.loads((OUT/'summary.json').read_text())
counts=load('counts')
st.info(f"Alcance: {meta['scope']} · {len(meta['requested_symbols'])} símbolos predefinidos · 01–28 diciembre UTC. El ranking es interno al panel.")
a,b,c=st.columns(3)
a.metric('Archivos verificados',f"{meta['archive_status'].get('verified',0):,}")
b.metric('Velas 1m auditadas',f"{meta['raw_rows']:,}")
c.metric('Observaciones forward',f"{counts.loc[counts.split.eq('forward'),'n'].sum():,}")
h=st.radio("Horizonte (min)",[15,60],horizontal=True)
ep=st.radio("Objetivo",["range_pct","signed_ret"],format_func=lambda x: "Magnitud · rango futuro" if x=="range_pct" else "Retorno firmado · continuidad",horizontal=True)
summary=load('conditional')
m=load('matched')
cond=st.selectbox("Condición congelada",m.condition.unique(),index=list(m.condition.unique()).index('Flow quintil superior'))
x=m[(m.horizon==h)&(m.endpoint==ep)&(m.condition==cond)]
st.subheader("Diferencia frente a controles comparables")
st.caption("Día UTC × bins de volatilidad y retorno absoluto previo. IC bootstrap temporal 3 días, 20.000 réplicas; Holm 64 contrastes.")
xx=x.assign(err_up=x.hi-x.delta,err_down=x.delta-x.lo)
fig=px.bar(xx,x='split',y='delta',error_y='err_up',error_y_minus='err_down',color='split',labels={'delta':'Diferencia (pp)','split':'Período'},category_orders={'split':['explore','check','forward']})
fig.add_hline(y=0,line_dash='dot');st.plotly_chart(fig,width='stretch')
st.dataframe(x[['split','n_treated','n_matched','coverage','delta','lo','hi','p_holm']],width='stretch',hide_index=True)
st.subheader("Baseline y condición")
t=summary[(summary.horizon==h)&summary.condition.isin(['Baseline',cond])]
st.dataframe(t,width='stretch',hide_index=True)
if cond=='Flow quintil superior':
    st.subheader("Estabilidad del Flow")
    w=load('weekly');w=w[(w.horizon==h)&(w.endpoint==ep)&(w.split=='forward')]
    fig=px.bar(w,x='week',y='delta',labels={'delta':'Diferencia (pp)','week':'Semana forward'});fig.add_hline(y=0);st.plotly_chart(fig,width='stretch')
    wa=load('within_asset');st.dataframe(wa[(wa.horizon==h)&(wa.endpoint==ep)],width='stretch',hide_index=True)
    st.caption("Control adicional dentro del mismo activo. Cobertura baja o nula impide extrapolar.")
    z=load('assets');z=z[(z.split=='forward')&(z.horizon==h)&(z.endpoint==ep)].sort_values('delta')
    st.dataframe(z,width='stretch',hide_index=True)
st.subheader("Información incremental")
i=load('incremental');i=i[(i.horizon==h)&(i.endpoint==ep)]
st.plotly_chart(px.bar(i,x='model',y='mae',color='split',barmode='group',labels={'mae':'MAE (%)'}),width='stretch')
st.dataframe(i,width='stretch',hide_index=True)
st.caption("Ridge entrenado exclusivamente en septiembre–octubre; mismo panel y features V1.3. No reproduce coeficientes del censo.")
st.subheader("Exploración de observaciones forward")
p=OUT/'observations'
if p.exists():
    day=st.selectbox("Día UTC",pd.date_range('2026-12-01','2026-12-28').strftime('%Y-%m-%d'))
    sym=st.selectbox("Símbolo",meta['requested_symbols'])
    with duckdb.connect() as db:
        q=db.execute("SELECT available_at,label_available_at,rank,rank_pct,ret15,vol15,range_pct,signed_ret FROM read_parquet(?,hive_partitioning=true) WHERE day=CAST(? AS DATE) AND horizon=? AND symbol=? ORDER BY available_at",[str(p/'*/*/*.parquet'),day,h,sym]).df()
    for col in ['available_at','label_available_at']:q[col]=pd.to_datetime(q[col],unit='ms',utc=True)
    st.caption("Tabla retrospectiva de resultados, NO replay causal: las etiquetas sólo son conocidas en label_available_at.")
    st.dataframe(q,width='stretch',hide_index=True)
with st.expander("Cobertura y protocolo"):
    st.dataframe(counts,width='stretch',hide_index=True)
    st.markdown((ROOT/'PROTOCOL.md').read_text())
    st.download_button("Auditoría CSV",(OUT/'coverage.csv').read_bytes(),file_name="v14_coverage.csv",mime="text/csv")
