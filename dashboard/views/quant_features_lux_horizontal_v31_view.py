"""Structural behavior inspector. No changes to V2/V3."""
import json
from pathlib import Path
import pandas as pd
import plotly.graph_objects as go
from engine.live.data.quant_features_lux_horizontal_v1 import sha,utc,STEP
from engine.live.data.quant_features_lux_horizontal_v31 import VERSION,cohorts,select
from engine.live.data.quant_features_lux_horizontal_v3 import HORIZONS
from dashboard.views.quant_features_lux_horizontal_v3_view import chart


def render_lux_v31(st,root):
    st.subheader('Horizontal Reference Lab · LUX V3.1 — Structural Behavior')
    st.caption('V2/V3 congeladas. Investigación exploratoria: PRE termina antes de la vela de activación. Recuperación = cierre arriba de la banda seguido de cierre abajo durante la vida conocida del nivel; no demuestra soporte defendido. Base y tendencia son proxies, no clasificación validada.')
    runs=[]
    for p in sorted(Path(root).parent.iterdir()):
        try:m=json.loads((p/'summary.json').read_text())
        except (OSError,ValueError):continue
        if m.get('version')==VERSION and m.get('phase')=='COMPLETE':runs.append(p)
    if not runs:st.info('Ejecutá quant_features_lux_horizontal_v31 sobre V3.');return
    p=st.selectbox('Corrida V3.1',runs,format_func=lambda x:x.name);m=json.loads((p/'summary.json').read_text())
    @st.cache_data(show_spinner=False)
    def read(path,digest):
        if sha(path)!=digest:raise ValueError('Hash mismatch '+str(path))
        return pd.read_csv(path)
    def get(n):return read(p/n,m['hashes'][n])
    try:e,j,o,s=[get(n) for n in ('events.csv.gz','members.csv.gz','outcomes.csv.gz','stats.csv')]
    except (OSError,ValueError,KeyError) as exc:st.error(str(exc));return
    names={'ALL':'Todas','VOL4':'Volumen ≥4x','AGE24':'Volumen ≥4x + edad ≥24h','BASE3':'Volumen ≥4x + rango 6h ≤3%','AGE24_BASE3':'Volumen ≥4x + edad ≥24h + rango 6h ≤3%','VOL4_CONTRACTION':'Volumen ≥4x + ATR y volumen PRE ≤0,75x','VOL4_RECLAIM':'Volumen ≥4x + recuperación','VOL4_CONTINUATION':'Volumen ≥4x + continuación (proxy)','VOL4_OTHER':'Volumen ≥4x + otras'}
    c=st.columns(3);rule=c[0].selectbox('Hipótesis V3.1',list(names),index=4,format_func=names.get);cd=c[1].selectbox('Separación de señales',[-1,0,60,120,240],index=3,format_func=lambda x:'Primera elegible por episodio consecutivo' if x==-1 else ('Sin separación' if x==0 else f'{x} min por símbolo'));h=c[2].selectbox('Horizonte POST V3.1',HORIZONS,index=2)
    q=cohorts(e)[rule];sym=st.selectbox('Símbolo V3.1',['Todos']+sorted(e.symbol.unique()));q=q if sym=='Todos' else q[q.symbol==sym]
    beh=st.selectbox('Comportamiento PRE',['Todos','RECLAIM','CONTINUATION','OTHER','UNKNOWN']);q=q if beh=='Todos' else q[q.behavior==beh]
    c=st.columns(3);base=c[0].number_input('Base mínima en horas (rango ≤3%)',min_value=0.,value=0.,step=1.);atr=c[1].number_input('ATR relativo 6h máximo (0 = sin filtro)',min_value=0.,value=0.,step=.1);vol=c[2].number_input('Volumen PRE relativo 6h máximo (0 = sin filtro)',min_value=0.,value=0.,step=.1)
    if base>0:q=q[q.base_hours_3pct>=base]
    if atr>0:q=q[q.atr_ratio_6h<=atr]
    if vol>0:q=q[q.volume_ratio_pre_6h<=vol]
    a=select(q,cd);y=o[(o.event_id.isin(a.event_id))&(o.horizon_min==h)];k=y[y.status=='OK'];c=st.columns(5);c[0].metric('Elegibles',len(q));c[1].metric('Seleccionadas',len(a));c[2].metric('Evaluables',len(k));c[3].metric('Media neta',f'{k.net_pct.mean():.3f}%' if len(k) else 'N/D');c[4].metric('Mediana neta',f'{k.net_pct.median():.3f}%' if len(k) else 'N/D')
    st.caption('Se conserva la primera señal elegible; no se elige la mejor a posteriori. Separación por símbolo, no cartera. Episodio: activaciones V3 en velas consecutivas. Costes y POST heredados de V3. N/D = falta de cobertura o denominador cero.')
    st.write('Comparación de hipótesis sin filtros personalizados (mismo horizonte y separación)');st.dataframe(s[(s.scope==('ALL' if sym=='Todos' else sym))&(s.cooldown_min==cd)&(s.horizon_min==h)],use_container_width=True)
    if a.empty:st.info('Sin señales seleccionadas.');return
    post=st.checkbox('Mostrar POST V3.1 y resultados',False);order=st.selectbox('Orden V3.1',['signal_ms','volume_ratio','focus_age_hours','base_hours_3pct']);a=a.sort_values(order,ascending=order=='signal_ms');table=a[['event_id','symbol','signal_ms','behavior','focus_center','focus_age_hours','volume_ratio','base_hours_3pct','range_6h_pct','atr_ratio_6h','volume_ratio_pre_6h','touch_runs','episode_position','room_pct']].assign(utc=utc(a.signal_ms));
    if post:table=table.merge(y[['event_id','status','net_pct','mfe_pct','mae_pct']],on='event_id',how='left')
    st.dataframe(table,use_container_width=True);r=a.set_index('event_id');eid=st.selectbox('Activación V3.1',a.event_id.tolist(),format_func=lambda x:f"{r.loc[x,'symbol']} · {utc(r.loc[x,'signal_ms'])} · {r.loc[x,'behavior']}");z=r.loc[eid];members=j[j.event_id==eid].sort_values('high',ascending=False);mid=st.selectbox('Horizontal activado V3.1',members.memory_id.tolist(),format_func=lambda x:f"{members.set_index('memory_id').loc[x,'center']:.8g}");days=st.selectbox('Días PRE V3.1',[1,2,4,7],index=2);b=get(f'{z.symbol}_bars.csv.gz');f=chart(b,z,members,days,post,h,mid)
    # Highlight precisely the PRE suffix used by the base proxy.
    if pd.notna(z.base_hours_3pct) and z.base_hours_3pct>0:
        end=int(z.asof_ms);start=end-int(z.base_hours_3pct*2-1)*STEP;w=b[b.close_ms.between(start,end)];f.add_shape(type='rect',x0=utc(start),x1=utc(end),y0=w.low.min(),y1=w.high.max(),fillcolor='rgba(90,150,210,.15)',line=dict(color='#6295ce',dash='dot'),row=1,col=1)
    st.plotly_chart(f,use_container_width=True);st.caption('Caja azul: ventana PRE más larga de la rejilla 1/2/3/4/6/8/12/24h cuyo rango máximo es 3%. Las métricas se refieren al foco original, aunque selecciones otro horizontal.');st.dataframe(z.to_frame('valor'),use_container_width=True)
    st.write('Activaciones del mismo episodio (diagnóstico posterior, no selector)');ep=e[e.episode_id==z.episode_id];ep=ep if post else ep[ep.signal_ms<=z.signal_ms];st.dataframe(ep[['event_id','signal_ms','episode_position','focus_center','volume_ratio']],use_container_width=True)
    if post:st.dataframe(o[o.event_id==eid],use_container_width=True)
    st.download_button('Exportar seleccionadas V3.1',a.to_csv(index=False).encode(),'lux_v31_selected.csv');st.download_button('Exportar POST seleccionadas',o[o.event_id.isin(a.event_id)].to_csv(index=False).encode(),'lux_v31_outcomes.csv')
