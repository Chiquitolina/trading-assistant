"""Read-only SHORT inspector, separate from LONG V3.3."""
import json
from pathlib import Path
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data import quant_features_lux_short_v1 as sh
from engine.live.data import quant_features_lux_horizontal_v32 as v32
from engine.live.data import quant_features_lux_horizontal_v31 as v31

def chart(b,e,level,days=4,post=False,h=60):
    t=int(e.signal_ms);d=b[b.close_ms.between(t-days*sh.DAY,t+(h*60000 if post else 0))];x=sh.v1.utc(d.close_ms);f=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.8,.2],vertical_spacing=.03)
    f.add_trace(go.Candlestick(x=x,open=d.open,high=d.high,low=d.low,close=d.close,name='Precio 30m'),row=1,col=1);f.add_trace(go.Bar(x=x,y=d.quote_volume,name='Volumen quote'),row=2,col=1)
    start=max(int(d.close_ms.min()),int(level.first_seen_ms));f.add_shape(type='rect',x0=sh.v1.utc(start),x1=sh.v1.utc(int(d.close_ms.max())),y0=float(level.low),y1=float(level.high),fillcolor='rgba(210,162,65,.18)',line=dict(color='#d5a34e'),row=1,col=1)
    f.add_trace(go.Scatter(x=sh.v1.utc([start,int(d.close_ms.max())]),y=[level.center]*2,mode='lines',name='Soporte conocido',line=dict(color='#d5a34e')),row=1,col=1)
    if e.base_hours_3pct>0:
        end=int(e.asof_ms);w=b[b.close_ms.between(end-int(e.base_hours_3pct*2-1)*sh.STEP,end)];f.add_shape(type='rect',x0=sh.v1.utc(int(w.close_ms.min())),x1=sh.v1.utc(end),y0=w.low.min(),y1=w.high.max(),fillcolor='rgba(90,150,210,.15)',line=dict(color='#6295ce',dash='dot'),row=1,col=1)
    f.add_vline(x=sh.v1.utc(t),line_dash='dash',line_color='#d65b65',row='all',col=1);f.update_layout(height=700,xaxis_rangeslider_visible=False,legend=dict(orientation='h'));return f

def render_short(st,root):
    st.subheader('LUX Short V1 · Structural Breakdown');st.caption('Offline 30m. Confirmación bajista, entrada hipotética en apertura siguiente. Sin funding ni ejecución 1m. PRE no incluye la vela de activación.')
    runs=[];extras=[]
    for p in sorted(Path(root).parent.iterdir()):
        try:m=json.loads((p/'summary.json').read_text())
        except (OSError,ValueError):continue
        if m.get('phase')!='COMPLETE':continue
        if m.get('version')==sh.VERSION:runs.append(p)
        elif m.get('version') in ('UQ_LUX_SHORT_V1_MATRIX30','UQ_LUX_SHORT_V1_CONTEXT'):extras.append((p,m))
    if not runs:st.info('Ejecutá quant_features_lux_short_v1 sobre una corrida V3.2 completa.');return
    p=st.selectbox('Corrida SHORT',runs,format_func=lambda x:x.name);m=json.loads((p/'summary.json').read_text());src=Path(m['plan']['parent']);pm=json.loads((src/'summary.json').read_text());digest=v32.hashfile(p/'summary.json')
    if v32.hashfile(src/'summary.json')!=m['plan']['parent_sha256']:st.error('Parent changed');return
    @st.cache_data(show_spinner=False)
    def read(path,h):
        if v32.hashfile(path)!=h:raise ValueError('Hash mismatch '+str(path))
        return pd.read_csv(path)
    def get(n):return read(p/n,m['hashes'][n])
    c=st.columns(3);rule=c[0].selectbox('Hipótesis SHORT',list(sh.RULES[9:])+list(sh.RULES[:9]),format_func=sh.LABELS.get,index=0);cd=c[1].selectbox('Separación min',[-1,0,60,120,240],index=3);pop=c[2].selectbox('Población',['ALL','UNSEEN_SYMBOLS'],index=0 if m['plan']['pilot'] else 1);h=st.selectbox('Time Exit 30m',sh.v3.HORIZONS,index=1)
    s=get('stats.csv');st.dataframe(s[(s.population==pop)&(s.cooldown_min==cd)&(s.horizon_min==h)],use_container_width=True)
    e=get('events.csv.gz');q=sh.cohorts(e)[rule];q=q[~q.symbol.isin(v32.PILOT)] if pop=='UNSEEN_SYMBOLS' else q;q=v31.select(q,cd).sort_values(['signal_ms','symbol']);sym=st.selectbox('Símbolo',['Todos']+sorted(q.symbol.unique()));q=q if sym=='Todos' else q[q.symbol==sym];st.metric('Activaciones seleccionadas',len(q))
    for r,z in extras:
        if z.get('parent_sha256')!=digest:continue
        if z['version']=='UQ_LUX_SHORT_V1_MATRIX30' and (z['rule'],z['population'],z['cooldown'])==(rule,pop,cd):
            mat=read(r/'matrix.csv',z['hashes']['matrix.csv']);g=mat[mat.horizon_min==h];pt=g.pivot(index='sl_pct',columns='tp_pct',values='mean_conservative_pct');fig=go.Figure(go.Heatmap(x=pt.columns,y=pt.index,z=pt.values,colorscale='RdBu',zmid=0));fig.update_layout(xaxis_title='TP %',yaxis_title='SL % (magnitud)');st.plotly_chart(fig,use_container_width=True);st.caption('Matriz 30m conservadora, no 1m.');st.dataframe(g,use_container_width=True)
    if q.empty:return
    st.dataframe(q[['event_id','symbol','signal_ms','focus_center','behavior','volume_ratio','signal_return_pct','base_hours_3pct','room_pct']].assign(utc=sh.v1.utc(q.signal_ms)),use_container_width=True);eid=st.selectbox('Activación SHORT',q.event_id.tolist());z=q[q.event_id==eid].iloc[0];post=st.checkbox('Mostrar POST',False);days=st.selectbox('Días PRE',[1,2,4,7],index=2)
    b=read(src/(z.symbol+'_bars.csv.gz'),pm['hashes'][z.symbol+'_bars.csv.gz']);j=read(p/'shards'/z.symbol/'members.csv.gz',json.loads((p/'shards'/z.symbol/'done.json').read_text())['hashes']['members.csv.gz']);j=j[j.event_id==eid];mid=st.selectbox('Horizontal',j.memory_id.tolist(),index=j.memory_id.tolist().index(z.focus_id));st.plotly_chart(chart(b,z,j[j.memory_id==mid].iloc[0],days,post,h),use_container_width=True);st.dataframe(z.to_frame('valor'),use_container_width=True)
    for r,mm in extras:
        if mm['version']=='UQ_LUX_SHORT_V1_CONTEXT' and mm['parent_sha256']==digest:
            ctx=read(r/'context.csv.gz',mm['hashes']['context.csv.gz']);st.write('Contexto de mercado al cierre');st.dataframe(ctx[ctx.close_ms.isin([z.asof_ms,z.signal_ms])],use_container_width=True)
    if post:
        n='outcomes.csv.gz';o=read(p/'shards'/z.symbol/n,json.loads((p/'shards'/z.symbol/'done.json').read_text())['hashes'][n]);st.dataframe(o[o.event_id==eid],use_container_width=True)
    st.download_button('Exportar señales SHORT',q.to_csv(index=False).encode(),'lux_short_signals.csv')
