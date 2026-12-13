"""Independent V3 activation inspector. V1/V2 remain available unchanged."""
import json
from pathlib import Path
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data.quant_features_lux_horizontal_v1 import STEP,sha,utc
from engine.live.data.quant_features_lux_horizontal_v3 import VERSION,HORIZONS

def chart(b,e,m,days=4,post=False,horizon=240,selected=None):
    t=int(e['signal_ms']);end=t+(horizon//30)*STEP if post else t
    d=b[b.close_ms.between(t-days*48*STEP,end)];f=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.8,.2],vertical_spacing=.03)
    f.add_trace(go.Candlestick(x=utc(d.close_ms),open=d.open,high=d.high,low=d.low,close=d.close,name='Precio 30m (hora de cierre)'),row=1,col=1)
    f.add_trace(go.Bar(x=utc(d.close_ms),y=d.quote_volume,name='Volumen quote'),row=2,col=1)
    mid=selected or e['focus_id'];q=m[m.memory_id==mid]
    for r in q.itertuples():
        start=max(int(d.close_ms.min()),int(r.first_seen_ms));stop=t
        f.add_shape(type='rect',x0=utc(start),x1=utc(stop),y0=r.low,y1=r.high,fillcolor='rgba(223,172,77,0.16)',line_width=0,row=1,col=1)
        f.add_trace(go.Scatter(x=[utc(start),utc(stop)],y=[r.center]*2,name='Horizontal activado',mode='lines',line=dict(color='#e5bc5c',width=2)),row=1,col=1)
    f.add_vline(x=utc(t),line_color='#e5bc5c',line_dash='dash',row='all',col=1)
    if post and len(d[d.close_ms>t]):
        r=d[d.close_ms>t].iloc[0]
        if r.close_ms==t+STEP:f.add_trace(go.Scatter(x=[utc(r.close_ms)],y=[r.open],mode='markers',name='Entrada (apertura de esta vela)',marker=dict(size=10,symbol='triangle-up',color='#54b48d')),row=1,col=1)
    f.update_layout(height=700,xaxis_rangeslider_visible=False,legend=dict(orientation='h'));return f

def render_lux_v3(st,root):
    st.subheader('Horizontal Reference Lab · LUX V3 — Structural Activation')
    st.caption('V2 congelada. Una señal por símbolo y cierre con ruptura alcista; todos los niveles cruzados se conservan. Exploratorio, sin selección por referencia manual, sin cartera ni independencia temporal. PRE termina en el cierre anterior; volumen y penetración se conocen al cierre de activación.')
    runs=[]
    for p in sorted(Path(root).parent.iterdir()):
        try:m=json.loads((p/'summary.json').read_text())
        except (OSError,ValueError):continue
        if m.get('version')==VERSION and m.get('phase')=='COMPLETE':runs.append(p)
    if not runs:st.info('Ejecutá quant_features_lux_horizontal_v3 sobre V2.');return
    p=st.selectbox('Corrida V3',runs,format_func=lambda p:p.name);manifest=json.loads((p/'summary.json').read_text())
    @st.cache_data(show_spinner=False)
    def read(path,digest):
        if sha(path)!=digest:raise ValueError('Hash mismatch '+str(path))
        return pd.read_csv(path)
    def get(n):return read(p/n,manifest['hashes'][n])
    try:e,m,o,s=get('events.csv.gz'),get('members.csv.gz'),get('outcomes.csv.gz'),get('stats.csv')
    except (OSError,ValueError,KeyError) as exc:st.error(str(exc));return
    c=st.columns(3);c[0].metric('Eventos únicos símbolo/cierre',len(e));c[1].metric('Rupturas de niveles originales',len(m));c[2].metric('Símbolos',e.symbol.nunique())
    st.caption(f"Costes por lado: comisión {manifest['fee_bps']} bps y slip {manifest['slip_bps']} bps. Entrada próxima apertura, salida cierre del horizonte; sin TP/SL, funding ni apalancamiento. MFE/MAE brutos.")
    view=st.radio('Vista V3',['Eventos y gráfico','Estadísticas de activación'],horizontal=True)
    c=st.columns(3);sym=c[0].selectbox('Símbolo V3',['Todos']+sorted(e.symbol.unique()));h=c[1].selectbox('Horizonte POST (min)',HORIZONS,index=3);vol=c[2].number_input('Volumen relativo mínimo (0 = sin filtro)',min_value=0.,value=0.,step=.5)
    q=e if sym=='Todos' else e[e.symbol==sym]
    if vol>0:q=q[q.volume_ratio>=vol]
    fam=st.selectbox('Familia del nivel foco',['Todas']+sorted({f for x in e.focus_families for f in x.split('|')}))
    if fam!='Todas':q=q[q.focus_families.map(lambda x:fam in x.split('|'))]
    c=st.columns(3);age=c[0].number_input('Antigüedad mínima foco (h)',min_value=0.,value=0.,step=6.);room=c[1].number_input('Room mínimo (%) · 0 sin filtro',min_value=0.,value=0.,step=.25);maxbase=c[2].number_input('Rango PRE 6h máximo (%) · 0 sin filtro',min_value=0.,value=0.,step=.5)
    q=q[q.focus_age_hours>=age]
    if room>0:q=q[q.room_pct>=room]
    if maxbase>0:q=q[q.range_6h_pct<=maxbase]
    y=o[(o.horizon_min==h)&o.event_id.isin(q.event_id)];k=y[y.status=='OK'];c=st.columns(4);c[0].metric('Eventos filtrados',len(q));c[1].metric('Evaluables',len(k));c[2].metric('Media neta',f'{k.net_pct.mean():.3f}%' if len(k) else 'N/D');c[3].metric('Mediana neta',f'{k.net_pct.median():.3f}%' if len(k) else 'N/D')
    st.caption('Los resultados pueden solaparse incluso después de agrupar por vela. El nivel foco se elige por el borde superior más alto cruzado, no por cercanía a referencias. Room se calcula al cierre de activación contra memoria PRE, N/D si no hay nivel superior conocido.')
    if view=='Estadísticas de activación':
        from engine.live.data.quant_features_lux_horizontal_v3 import statistics
        if len(q):
            t=statistics(q,o[o.event_id.isin(q.event_id)]);st.dataframe(t[t.horizon_min==h],use_container_width=True);st.download_button('Descargar estadísticas filtradas',t.to_csv(index=False).encode(),'lux_v3_stats_filtered.csv')
        st.write('Estadística original sin filtros');st.dataframe(s[(s.horizon_min==h)&(s.scope==('ALL' if sym=='Todos' else sym))],use_container_width=True)
    else:
        if q.empty:st.info('No hay eventos con esos filtros.')
        else:
            post=st.checkbox('Mostrar POST y resultados individuales',False);sort=st.selectbox('Orden de eventos',['signal_ms','volume_ratio','signal_return_pct','focus_age_hours','room_pct']);q=q.sort_values(sort,ascending=sort=='signal_ms')
            cols=['symbol','signal_ms','levels','focus_center','focus_families','focus_age_hours','focus_distance_pre_pct','volume_ratio','signal_return_pct','penetration_pct','room_pct','drawdown_24h_pct','recovery_24h_pct','range_6h_pct','efficiency_4h']
            st.dataframe(q[cols].assign(signal_utc=utc(q.signal_ms)),use_container_width=True)
            r=q.set_index('event_id');eid=st.selectbox('Seleccionar activación',q.event_id.tolist(),format_func=lambda x:f"{r.loc[x,'symbol']} · {utc(r.loc[x,'signal_ms'])} · vol {r.loc[x,'volume_ratio']:.2f}x");z=r.loc[eid];members=m[m.event_id==eid].sort_values('high',ascending=False)
            mid=st.selectbox('Horizontal cruzado',members.memory_id.tolist(),format_func=lambda x:f"{members.set_index('memory_id').loc[x,'center']:.8g} · {members.set_index('memory_id').loc[x,'families']}")
            days=st.selectbox('Días PRE gráfico',[1,2,4,7],index=2);b=get(f"{z.symbol}_bars.csv.gz");st.plotly_chart(chart(b,z,members,days,post,h,mid),use_container_width=True)
            st.write('Características disponibles al cierre de activación');st.dataframe(z.to_frame('valor'),use_container_width=True);st.write('Niveles cruzados de memoria PRE');st.dataframe(members,use_container_width=True)
            if post:st.dataframe(o[o.event_id==eid],use_container_width=True)
    st.download_button('Descargar eventos PRE y activación',q.to_csv(index=False).encode(),'lux_v3_events.csv');st.download_button('Descargar miembros',m[m.event_id.isin(q.event_id)].to_csv(index=False).encode(),'lux_v3_members.csv');st.download_button('Descargar resultados POST',o[o.event_id.isin(q.event_id)].to_csv(index=False).encode(),'lux_v3_outcomes.csv')
