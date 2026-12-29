import calendar
import numpy as np
import plotly.graph_objects as go
import streamlit as st
from components.ui import setup,universe,horizon,table,chart
from services.metrics import weighted,METRICS
s=setup('Calendario de comportamiento','Días UTC · métricas retrospectivas; no días buenos/malos para operar.')
u=universe(s); h=horizon();m=st.selectbox('Métrica',list(METRICS),format_func=METRICS.get)
d=weighted(s.read('daily',[('symbol','in',s.symbols(u)),('horizon','=',h)]),['day'])
weeks=calendar.monthcalendar(2026,11)
values=dict(zip(d.day,d[m]))
z=[[values.get(f'2026-11-{x:02d}',np.nan) if x else np.nan for x in w] for w in weeks]
labels=[[str(x) if x else '' for x in w] for w in weeks]
fig=go.Figure(go.Heatmap(z=z,x=['Lun','Mar','Mié','Jue','Vie','Sáb','Dom'],y=[str(i+1) for i in range(len(weeks))],text=labels,texttemplate='%{text}<br>%{z:.3f}',colorscale='RdBu' if m=='mean_ret' else 'Viridis',zmid=0 if m=='mean_ret' else None,hoverongaps=False,colorbar=dict(title=METRICS[m])))
fig.update_yaxes(autorange='reversed',showticklabels=False);fig.update_layout(height=420)
chart(fig)
day=st.selectbox('Seleccionar jornada',d.day.tolist())
metrics=d[d.day==day];table(metrics,'jornada')
table(d,'calendario')
