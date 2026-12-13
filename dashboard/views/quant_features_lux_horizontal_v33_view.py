"""V3.3 screen + execution inspector, read-only. Previous views remain intact."""
import json
from pathlib import Path
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data import quant_features_lux_horizontal_v33 as v33
from engine.live.data import quant_features_lux_horizontal_v31 as v31
from engine.live.data import quant_features_lux_horizontal_v1 as v1
from engine.live.data import quant_features_lux_horizontal_v32 as v32
from dashboard.views.quant_features_lux_horizontal_v3_view import chart


def render_lux_v33(st,root):
    st.subheader('LUX V3.3 · Structural Execution Research')
    st.caption('Sólo investigación offline. A/B/C se congelan después de septiembre; no son validación independiente. PRE y POST separados. Entrada anticipada independiente de las señales 30m.')
    base=Path(root).parent
    runs=[]; screens=[]; evals=[]
    for p in sorted(base.iterdir()):
        try:m=json.loads((p/'summary.json').read_text())
        except (OSError,ValueError):continue
        if m.get('phase')!='COMPLETE':continue
        if m.get('version')==v31.VERSION:runs.append(p)
        elif m.get('version')==v33.VERSION:
            if m.get('kind')=='SCREEN':screens.append(p)
            if m.get('kind')=='EVALUATION':evals.append(p)
    if not runs:st.info('No hay corridas V3.1/V3.2 completas.');return
    p=st.selectbox('Corrida padre V3.3',runs,format_func=lambda p:p.name,key='v33_parent');m=json.loads((p/'summary.json').read_text());digest=v32.hashfile(p/'summary.json')
    @st.cache_data(show_spinner=False)
    def read(path,digest,usecols=None):
        if v32.hashfile(path)!=digest:raise ValueError('Hash mismatch '+str(path))
        return pd.read_csv(path,usecols=usecols)
    def get(n,usecols=None):return read(p/n,m['hashes'][n],usecols)
    mode=st.radio('Vista V3.3',['Hipótesis y gráfico PRE','Matriz / cartera / ejecución 1m'],horizontal=True,key='v33_mode')
    if mode=='Matriz / cartera / ejecución 1m':
        options=[x for x in evals if json.loads((x/'summary.json').read_text()).get('parent_sha256')==digest]
        if not options:st.info('Ejecutá prepare y evaluate de V3.3 en el VPS. La vista no descarga ni simula en el proceso web.');return
        r=st.selectbox('Evaluación guardada',options,format_func=lambda x:x.name);z=json.loads((r/'summary.json').read_text());st.json({k:v for k,v in z.items() if k not in ('hashes','symbols')},expanded=False)
        def rg(n):return read(r/n,z['hashes'][n])
        mat=rg('matrix.csv');h=st.selectbox('Time Exit de matriz',z['horizons'],index=z['horizons'].index(z['portfolio_horizon']));x=mat[mat.horizon_min==h];pivot=x.pivot(index='sl_pct',columns='tp_pct',values='mean_net_pct')
        fig=go.Figure(go.Heatmap(x=pivot.columns,y=pivot.index,z=pivot.values,colorscale='RdBu',zmid=0,colorbar=dict(title='Media neta %')));fig.update_layout(xaxis_title='TP %',yaxis_title='SL magnitud %',height=480);st.plotly_chart(fig,use_container_width=True);st.dataframe(x,use_container_width=True)
        st.caption('Resolución 1m: si ambos umbrales se alcanzan dentro del mismo minuto y no se resuelve por apertura, se asume SL primero. Costes incluidos. Sin financiación ni modelo de liquidez.')
        st.write('Cartera con TP/SL y horizonte guardados');st.dataframe(rg('portfolio.csv'),use_container_width=True)
        if 'portfolio_grid.csv' in z['hashes']:
            pg=rg('portfolio_grid.csv');hh=st.selectbox('Time Exit cartera matriz',sorted(pg.horizon_min.unique()));slots=st.slider('Slots matriz cartera',1,10,1);g=pg[(pg.horizon_min==hh)&(pg.slots==slots)];pt=g.pivot(index='sl_pct',columns='tp_pct',values='return_pct');fg=go.Figure(go.Heatmap(x=pt.columns,y=pt.index,z=pt.values,zmid=0,colorscale='RdBu'));fg.update_layout(xaxis_title='TP %',yaxis_title='SL magnitud %');st.plotly_chart(fg,use_container_width=True);st.dataframe(g,use_container_width=True)
        ent=rg('entries.csv.gz');tr=rg('trades.csv.gz');st.write('Entradas, incluyendo retests no activados');st.dataframe(ent,use_container_width=True)
        if tr.empty:return
        eid=st.selectbox('Trade individual',tr.event_id.tolist());t=tr[tr.event_id==eid].iloc[0];prep=Path(z['prepared']);pm=json.loads((prep/'summary.json').read_text());
        if v32.hashfile(prep/'summary.json')!=z['prepared_sha256']:st.error('Manifest 1m cambiado');return
        rec=next(x for x in pm['records'] if x['symbol']==t.symbol);n=t.symbol+'_1m.csv.gz';b=read(prep/'minutes'/n,rec['hashes'][n]);post=st.checkbox('Mostrar POST ejecución 1m',False);end=int(t.exit_ms) if post else int(t.entry_ms);d=b[b.close_ms.between(int(t.signal_ms)-120*v33.MIN,end)];f=go.Figure(go.Candlestick(x=v1.utc(d.close_ms),open=d.open,high=d.high,low=d.low,close=d.close));f.add_vline(x=v1.utc(int(t.signal_ms)),line_dash='dot',line_color='#e5bc5c');f.add_vline(x=v1.utc(int(t.entry_ms)),line_color='#6295ce');
        if post:f.add_hline(y=t.entry_price);f.add_vline(x=v1.utc(int(t.exit_ms)),line_color='#c65b5b');st.json(t.to_dict())
        f.update_layout(height=600,xaxis_rangeslider_visible=False);st.plotly_chart(f,use_container_width=True);return
    e=get('events.csv.gz');c=st.columns(3);rule=c[0].selectbox('Hipótesis (NUEVA A/B/C destacadas)',list(v33.NEW)+list(v33.OLD),format_func=v33.LABELS.get,index=2);cd=c[1].selectbox('Separación min',[-1,0,60,120,240],index=3);pop=c[2].selectbox('Población',['UNSEEN_SYMBOLS','ALL']);h=st.selectbox('Time Exit de comparación 30m',v33.v3.HORIZONS,index=1);q=v33.cohorts(e)[rule];q=q[~q.symbol.isin(v32.PILOT)] if pop=='UNSEEN_SYMBOLS' else q;sym=st.selectbox('Símbolo',['Todos']+sorted(q.symbol.unique()));q=q if sym=='Todos' else q[q.symbol==sym];a=v31.select(q,cd).sort_values(['signal_ms','symbol']);st.metric('Activaciones seleccionadas',len(a));st.caption('Hipótesis NUEVA C usa base máxima exactamente 3, 4 o 6h; no se amplía a bases de 8h o más. Señales confirmadas usan cierre y volumen final sólo después del cierre 30m.')
    screen_opts=[x for x in screens if json.loads((x/'summary.json').read_text()).get('parent_sha256')==digest];ctx=None
    if screen_opts:
        sc=st.selectbox('Screen y contexto',screen_opts,format_func=lambda x:x.name);sm=json.loads((sc/'summary.json').read_text());stats=read(sc/'screen.csv',sm['hashes']['screen.csv']);st.write('Comparación 12 hipótesis (global, sin filtro de símbolo)');st.dataframe(stats[(stats.population==pop)&(stats.cooldown_min==cd)&(stats.horizon_min==h)],use_container_width=True);ctx=read(sc/'context.csv.gz',sm['hashes']['context.csv.gz'])
    if a.empty:return
    cols=['event_id','symbol','signal_ms','asof_ms','behavior','focus_center','volume_ratio','signal_return_pct','base_hours_3pct','range_6h_pct','room_pct'];st.dataframe(a[cols].assign(utc=v1.utc(a.signal_ms)),use_container_width=True);eid=st.selectbox('Activación',a.event_id.tolist());z=a[a.event_id==eid].iloc[0];post=st.checkbox('Mostrar POST y métricas (diagnóstico)',False);days=st.selectbox('Días PRE',[1,2,4,7],index=2);b=get(z.symbol+'_bars.csv.gz')
    # Stream members; only selected event retained. Parent hash verified.
    @st.cache_data(show_spinner=False)
    def one_event(path,digest,eid):
        if v32.hashfile(path)!=digest:raise ValueError('Hash mismatch')
        parts=[c[c.event_id==eid] for c in pd.read_csv(path,chunksize=50000)];return pd.concat(parts,ignore_index=True)
    j=one_event(p/'members.csv.gz',m['hashes']['members.csv.gz'],eid);mid=st.selectbox('Horizontal',j.memory_id.tolist(),index=j.memory_id.tolist().index(z.focus_id));f=chart(b,z,j,days,post,h,mid)
    if z.base_hours_3pct>0:
        end=int(z.asof_ms);start=end-int(z.base_hours_3pct*2-1)*v1.STEP;w=b[b.close_ms.between(start,end)];f.add_shape(type='rect',x0=v1.utc(start),x1=v1.utc(end),y0=w.low.min(),y1=w.high.max(),fillcolor='rgba(90,150,210,.15)',line=dict(color='#6295ce',dash='dot'),row=1,col=1)
    st.plotly_chart(f,use_container_width=True);st.dataframe(z.to_frame('valor'),use_container_width=True)
    if ctx is not None:st.write('Contexto conocido al PRE y confirmación (UTC)');st.dataframe(ctx[ctx.close_ms.isin([z.asof_ms,z.signal_ms])],use_container_width=True)
    if post:st.dataframe(one_event(p/'outcomes.csv.gz',m['hashes']['outcomes.csv.gz'],eid),use_container_width=True)
    st.download_button('Exportar señales seleccionadas',a.to_csv(index=False).encode(),'lux_v33_signals.csv')
