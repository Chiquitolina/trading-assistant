"""Read-only structure-first research tab; no compute on Streamlit."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_structure_v168c62 import VERSION, M, bars
from engine.live.data.quant_features_portfolio_v168c5 import sha
from engine.live.data.rsi_market_history_v351 import load_symbol
from engine.live.data.rsi_pump_divergence_v2 import wilder


def chart(grid,origin,row,atlas,tf,pre_min,post_min,show_post):
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots
    t=int(row.close_ms);start=t-pre_min*M;end=t+post_min*M if show_post else t
    a,e=bars(grid,origin,tf);use=(e>start)&(e<=end);b=a[use];x=pd.to_datetime(e[use]-tf*M,unit='ms',utc=True);dt=lambda x:pd.to_datetime(int(x),unit='ms',utc=True)
    fig=make_subplots(rows=3,cols=1,shared_xaxes=True,row_heights=[.68,.16,.16],vertical_spacing=.03)
    fig.add_trace(go.Candlestick(x=x,open=b[:,0],high=b[:,1],low=b[:,2],close=b[:,3],name='Precio'),row=1,col=1)
    fig.add_trace(go.Bar(x=x,y=b[:,5],name='Volumen quote',marker_color=np.where(b[:,3]>=b[:,0],'#369b80','#c76262')),row=2,col=1)
    fig.add_trace(go.Scatter(x=x,y=wilder(a[:,3],6)[use],name='RSI6 (informativo)',connectgaps=False),row=3,col=1)
    for v in atlas.itertuples():
        if v.known_ms>t:raise ValueError('Future level in snapshot')
        selected=v.level_id==row.level_id and v.method==row.method;begin=max(start,v.known_ms)
        if begin>=end:continue
        color='#dbac50' if selected else '#bc6565' if v.low>row.price else '#359e82' if v.high<row.price else '#8998ad'
        dash='dash' if v.method=='HLL_NATIVE' else 'solid'
        fig.add_shape(type='rect',x0=dt(begin),x1=dt(end),y0=v.low,y1=v.high,fillcolor=color,opacity=.22 if selected else .08,line=dict(color=color,width=2 if selected else 1,dash=dash),row=1,col=1)
        fig.add_trace(go.Scatter(x=[dt(begin),dt(end)],y=[v.center,v.center],mode='lines',name=f'{"FOCO " if selected else ""}{v.method} {v.level_tf}m',line=dict(color=color,dash=dash),hovertemplate=f'{v.level_id}<br>Confirmado {dt(v.known_ms)}<br>%{{y:.8g}}<extra></extra>'),row=1,col=1)
        if selected:
            for k in ('pivot1_ms','pivot2_ms'):
                stamp=getattr(v,k)
                if start<=stamp<t:fig.add_trace(go.Scatter(x=[dt(stamp)],y=[v.center],mode='markers',marker=dict(symbol='diamond',size=8,color=color),name=k,hovertemplate='Ancla temporal (centro de zona)<extra></extra>'),row=1,col=1)
    touch=json.loads(row.touch_times);fig.add_trace(go.Scatter(x=[dt(v) for v in touch if start<=v<=t],y=[row.center for v in touch if start<=v<=t],mode='markers+text',text=[str(i+row.contact_number-len(touch)+1) for i,v in enumerate(touch) if start<=v<=t],textposition='top center',marker=dict(color='#e1b458',size=11),name='Contactos confirmados (centro)'),row=1,col=1)
    points=[v for v in json.loads(row.excursion_points) if v[0] is not None and start<=v[0]<=t]
    if points:fig.add_trace(go.Scatter(x=[dt(v[0]) for v in points],y=[v[1] for v in points],mode='lines+markers',name='Extremos de retrocesos PRE',line=dict(color='#659bee',dash='dot'),marker=dict(size=9)),row=1,col=1)
    fig.add_vline(x=dt(t),line_dash='dash',line_color='#e1b458',row='all',col=1)
    fig.update_layout(height=770,xaxis_rangeslider_visible=False,hovermode='x unified',legend=dict(orientation='h'),margin=dict(l=8,r=10,t=20,b=10));fig.update_xaxes(range=[dt(start),dt(end)]);fig.update_yaxes(range=[0,100],row=3,col=1)
    return fig


def render(root):
    import streamlit as st
    root=Path(root).resolve();st.subheader('Detector de estructura y contexto · C.6.2')
    st.caption('Estructura primero. Todos los contactos de niveles confirmados, sin exigir RSI ni CVD. Datos históricos, no detector live. Resultados descriptivos; las señales y los niveles se solapan.')
    runs=[]
    for p in sorted(root.parent.iterdir()):
        if not p.is_dir() or (p/'RUNNING').exists() or not (p/'summary.json').exists():continue
        try:m=json.loads((p/'summary.json').read_text())
        except (ValueError,OSError):continue
        if m.get('version')==VERSION and m.get('phase')=='COMPLETE' and m.get('source_sha256')==sha(root/'summary.json'):runs.append(p)
    if not runs:st.info('Ejecutá primero el motor offline C.6.2. No depende de que termine C.6.1.');return
    p=st.selectbox('Corrida C.6.2',runs,format_func=lambda x:x.name);m=json.loads((p/'summary.json').read_text())
    @st.cache_data(show_spinner=False)
    def read(path,digest):
        if sha(path)!=digest:raise ValueError('Hash mismatch '+str(path))
        return pd.read_csv(path)
    def get(n):return read(p/n,m['file_hashes'][n])
    try:f=get('contacts.csv.gz');z=get('outcomes.csv.gz');atlas=get('atlas.csv.gz');stats=get('stats.csv');daily=get('daily.csv');coverage=get('coverage.csv')
    except (ValueError,OSError,KeyError) as exc:st.error(str(exc));return
    c=st.columns(3);c[0].metric('Contactos',len(f));c[1].metric('Compresiones',m['compressions']);c[2].metric('Símbolos',len(m['symbols']))
    mode=st.radio('Vista',['Contactos y gráfico','Estadística de compresión','Atlas de horizontales','Cobertura'],horizontal=True)
    if mode=='Cobertura':st.dataframe(coverage,use_container_width=True);return
    c=st.columns(4);symbol=c[0].selectbox('Símbolo',['Todos',*m['symbols']]);method=c[1].selectbox('Método',['Todos',*sorted(coverage.method.unique())]);tf=c[2].selectbox('TF horizontal',['Todos',*m['tfs']]);period=c[3].selectbox('Período',['Todos','dev','check'])
    q=f.copy();lv=atlas.copy()
    for col,v in [('symbol',symbol),('method',method),('level_tf',tf),('periodo',period)]:
        if v!='Todos':
            q=q[q[col].eq(v)]
            if col in lv:lv=lv[lv[col].eq(v)]
    if mode=='Atlas de horizontales':st.caption('Atlas retrospectivo; last_ms es el fin histórico observado y no una característica PRE.');st.dataframe(lv,use_container_width=True);st.download_button('Descargar atlas filtrado',lv.to_csv(index=False).encode(),'atlas_c62.csv');return
    h=st.selectbox('Horizonte de evaluación',m['horizons'],index=2);d=q.merge(z[z.horizon.eq(h)],on='event_id',validate='one_to_one')
    if mode=='Estadística de compresión':
        from engine.live.data.quant_features_structure_v168c62 import summarize
        s,day=summarize(q,z[z.horizon.eq(h)&z.event_id.isin(q.event_id)])
        st.caption('Comparar COMPRESSION vs MIXED/EXPANSION con mismo método, TF, aproximación y período. INSUFFICIENT significa menos de 4 contactos distintos. Tasas sobre resoluciones conocidas incluyendo ambiguas/no resueltas; expectativa por instante y día para reducir concentración. No prueba inferencial ni retorno de cuenta.')
        st.dataframe(s.round(4),use_container_width=True);st.dataframe(day.round(4),use_container_width=True);st.download_button('Descargar estadísticas',s.to_csv(index=False).encode(),'stats_c62.csv');return
    show=st.checkbox('Mostrar recorrido y resultados POST',True);c=st.columns(3);kind=c[0].selectbox('Estructura',['Todas','COMPRESSION','EXPANSION','MIXED','INSUFFICIENT']);side=c[1].selectbox('Aproximación',['Ambas','SUPPORT','RESISTANCE']);res=c[2].selectbox('Resolución POST',['Todas','BREAK','DEFENSE','AMBIGUOUS','UNRESOLVED','UNKNOWN']) if show else 'Todas'
    if kind!='Todas':d=d[d.compression.eq(kind)]
    if side!='Ambas':d=d[d.approach.eq(side)]
    if show and res!='Todas':d=d[d.resolution.eq(res)]
    if d.empty:st.info('Sin contactos para estos filtros');return
    order=st.selectbox('Orden',['close_ms','contact_number','excursion_ratio','range_ratio_10m']+(['break_net_pct','bounce_net_pct'] if show else []));d=d.sort_values(order,ascending=order in ('close_ms','excursion_ratio','range_ratio_10m'))
    cols=['symbol','method','level_tf','close_ms','approach','contact_number','compression','excursion_ratio','room_pct','btc_return_15m','breadth_15m']+(['resolution','break_net_pct','bounce_net_pct'] if show else [])
    table=d[cols].copy();table['close_ms']=pd.to_datetime(table.close_ms,unit='ms',utc=True);st.dataframe(table,use_container_width=True)
    st.download_button('Descargar contactos filtrados',(d if show else d[f.columns]).to_csv(index=False).encode(),'contactos_c62.csv')
    indexed=d.set_index('event_id',drop=False);ids=d.event_id.tolist();eid=st.selectbox('Seleccionar contacto',ids,format_func=lambda v:f"{indexed.loc[v,'symbol']} | {indexed.loc[v,'level_tf']}m | {pd.to_datetime(indexed.loc[v,'close_ms'],unit='ms',utc=True)} | {indexed.loc[v,'compression']}");row=indexed.loc[eid]
    c=st.columns(3);charttf=c[0].selectbox('Velas',[1,3,5,15,30,60,120],index=1);before=c[1].selectbox('PRE (min)',[120,360,720,1440,2880,10080],index=2);after=c[2].selectbox('POST (min)',[30,60,120,240],index=1)
    t=int(row.close_ms);current=atlas[atlas.symbol.eq(row.symbol)&atlas.known_ms.le(t)&atlas.last_ms.gt(t)].copy();focal=atlas[atlas.symbol.eq(row.symbol)&atlas.level_id.eq(row.level_id)&atlas.method.eq(row.method)]
    radius=st.slider('Distancia máxima para otras zonas (%)',.25,10.,2.,.25);current=current[(current.center/row.price-1).abs().le(radius/100)]
    current=current.assign(dist=(current.center/row.price-1).abs()).sort_values('dist').head(30).drop(columns='dist');current=pd.concat([current,focal]).drop_duplicates(['method','level_id'])
    try:
        dataset=Path(m['dataset']);dp=json.loads((dataset/'plan.json').read_text())
        if sha(dataset/'plan.json')!=m['dataset_plan_sha256']:raise ValueError('Dataset plan mismatch')
        g,meta=load_symbol(dataset,dp,row.symbol)
        if meta['sha256']!=m['source_hashes'][row.symbol]:raise ValueError('Dataset hash mismatch')
        st.plotly_chart(chart(g,dp['origin_ms'],row,current,charttf,before,after,show),use_container_width=True)
        st.caption('Amarillo: zona en estudio; sólida: independiente; discontinua: HLL. Las bandas se congelan al contacto y se extienden sólo para inspección. Contactos/anclas marcados al centro de banda, no como precios exactos. Línea azul: extremos observados de retrocesos PRE, por cierre de minuto. RSI6 informativo, no filtro. Otras zonas: hasta 30 próximas.')
        st.dataframe(row[f.columns].to_frame('PRE / al contacto'),use_container_width=True)
        if show:st.dataframe(z[z.event_id.eq(eid)],use_container_width=True)
    except (ValueError,OSError,KeyError) as exc:st.error(str(exc))
