"""Read-only structure-first research tab; no compute on Streamlit."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_structure_v168c62 import VERSION, M, bars
from engine.live.data.quant_features_portfolio_v168c5 import sha
from engine.live.data.rsi_market_history_v351 import load_symbol
from engine.live.data.rsi_pump_divergence_v2 import wilder


def sequence_metrics(row):
    """Descriptive PRE-only measurements on frozen C.6.2 contacts."""
    ts=json.loads(row.touch_times);exc=json.loads(row.excursion_pct)
    gaps=np.diff(ts)/M
    width=100*(row.high-row.low)/row.center
    return dict(sequence_minutes=(ts[-1]-ts[0])/M if len(ts)>1 else 0.,
                min_gap_minutes=float(min(gaps)) if len(gaps) else np.nan,
                max_gap_minutes=float(max(gaps)) if len(gaps) else np.nan,
                last_excursion_pct=exc[-1] if exc else np.nan,
                first_excursion_pct=exc[0] if exc else np.nan,
                last_vs_band=exc[-1]/width if exc and width>0 else np.nan)


def chart(grid,origin,row,atlas,tf,pre_min,post_min,show_post,show_volume=True,show_rsi=False):
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots
    t=int(row.close_ms);start=t-pre_min*M;end=t+post_min*M if show_post else t
    a,e=bars(grid,origin,tf);use=(e>start)&(e<=end);b=a[use];x=pd.to_datetime(e[use],unit='ms',utc=True);dt=lambda x:pd.to_datetime(int(x),unit='ms',utc=True)
    nr=1+int(show_volume)+int(show_rsi);heights=[1.] if nr==1 else [.8,.2] if nr==2 else [.70,.15,.15]
    fig=make_subplots(rows=nr,cols=1,shared_xaxes=True,row_heights=heights,vertical_spacing=.035)
    fig.add_trace(go.Candlestick(x=x,open=b[:,0],high=b[:,1],low=b[:,2],close=b[:,3],name='Precio'),row=1,col=1)
    if show_volume:fig.add_trace(go.Bar(x=x,y=b[:,5],name='Volumen',marker_color=np.where(b[:,3]>=b[:,0],'#369b80','#c76262')),row=2,col=1)
    if show_rsi:fig.add_trace(go.Scatter(x=x,y=wilder(a[:,3],6)[use],name='RSI6',connectgaps=False),row=nr,col=1)
    seen=set()
    for v in atlas.itertuples():
        if v.known_ms>t:raise ValueError('Future level in snapshot')
        selected=v.level_id==row.level_id and v.method==row.method;begin=max(start,v.known_ms)
        if begin>=end:continue
        color='#dbac50' if selected else '#bc6565' if v.low>row.price else '#359e82' if v.high<row.price else '#8998ad'
        dash='dash' if v.method=='HLL_NATIVE' else 'solid'
        fig.add_shape(type='rect',x0=dt(begin),x1=dt(end),y0=v.low,y1=v.high,fillcolor=color,opacity=.12 if selected else .035,line=dict(color=color,width=1 if selected else 0),layer='below',row=1,col=1)
        name='Horizontal foco' if selected else f'{v.method} {v.level_tf}m';key=(name,color)
        fig.add_trace(go.Scatter(x=[dt(begin),dt(end)],y=[v.center,v.center],mode='lines',name=name,showlegend=key not in seen,legendgroup=name,line=dict(color=color,dash=dash,width=2 if selected else 1),opacity=1 if selected else .45,hovertemplate=f'{v.level_id}<br>Confirmado {dt(v.known_ms)}<br>%{{y:.8g}}<extra></extra>'),row=1,col=1);seen.add(key)
    touch=json.loads(row.touch_times);points=json.loads(row.excursion_points);exc=json.loads(row.excursion_pct)
    # Use the intersection of the contact minute range with the zone, not the band center.
    tx=[];ty=[];labels=[];touch_price={}
    for j,v in enumerate(touch):
        k=(v-origin)//M-1
        if not (0<=k<len(grid)):continue
        l,h=grid[k,2],grid[k,1];lo=max(l,row.low);hi=min(h,row.high)
        if not np.isfinite([lo,hi]).all() or lo>hi:continue
        y=hi if row.approach=='SUPPORT' else lo;touch_price[v]=y
        if start<=v<=t:tx.append(dt(v));ty.append(y);labels.append('C'+str(j+row.contact_number-len(touch)+1))
    fig.add_trace(go.Scatter(x=tx,y=ty,mode='markers+text',text=labels,textposition='top center',marker=dict(color='#e1b458',size=10),name='Contactos (intersección vela/zona)'),row=1,col=1)
    # Show each excursion separately, bounded by its two contacts. No fictitious long trendline.
    for j,(stamp,price) in enumerate(points):
        if stamp is None or j+1>=len(touch) or not(start<=touch[j]<=stamp<=touch[j+1]<=t):continue
        left,right=touch[j:j+2]
        if left not in touch_price or right not in touch_price:continue
        fig.add_trace(go.Scatter(x=[dt(left),dt(stamp),dt(right)],y=[touch_price[left],price,touch_price[right]],mode='lines+markers+text',text=['',f'R{j+1}: {exc[j]:.2f}%' if j<len(exc) else f'R{j+1}',''],textposition='bottom center' if row.approach=='RESISTANCE' else 'top center',name='Retrocesos PRE (esquema)',showlegend=j==0,legendgroup='excursions',line=dict(color='#659bee',dash='dot',width=1.5),marker=dict(size=[0,7,0]),hovertemplate='%{y:.8g}<extra></extra>'),row=1,col=1)
    fig.add_vline(x=dt(t),line_dash='dash',line_color='#e1b458',row='all',col=1)
    fig.update_layout(height=700,xaxis_rangeslider_visible=False,hovermode='x unified',legend=dict(orientation='h'),margin=dict(l=8,r=10,t=25,b=10));fig.update_xaxes(range=[dt(start),dt(end)],rangeslider_visible=False)
    if show_rsi:fig.update_yaxes(range=[0,100],row=nr,col=1)
    return fig


def render(root):
    import streamlit as st
    root=Path(root).resolve();st.subheader('Detector de estructura y contexto · C.6.2.4')
    st.caption('Estructura primero. Todos los contactos de niveles confirmados, sin exigir RSI ni CVD. Datos históricos, no detector live. Resultados descriptivos; las señales y los niveles se solapan.')
    if st.checkbox('Horizontal Reference Lab · LUX V1',False):
        from dashboard.views.quant_features_lux_horizontal_v1_view import render_lux
        render_lux(st,root);return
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
    mode=st.radio('Vista',['Contactos y gráfico','Estadística de compresión','Atlas de horizontales','Atlas 15D · Horizontales 30m','Auditoría de horizontales 30m','Zonas estructurales persistentes','Cobertura'],horizontal=True)
    if mode=='Atlas 15D · Horizontales 30m':
        from dashboard.views.quant_features_atlas_v168c622 import render_atlas
        render_atlas(st,m,atlas,f);return
    if mode=='Auditoría de horizontales 30m':
        from dashboard.views.quant_features_horizontal_v168c623_view import render_horizontal
        render_horizontal(st,m,atlas,f);return
    if mode=='Zonas estructurales persistentes':
        from dashboard.views.quant_features_zones_v168c624_view import render_zones
        render_zones(st,m,atlas);return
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
    show=st.checkbox('Mostrar recorrido y resultados POST',False);c=st.columns(3);kind=c[0].selectbox('Estructura',['Todas','COMPRESSION','EXPANSION','MIXED','INSUFFICIENT']);side=c[1].selectbox('Aproximación',['Ambas','SUPPORT','RESISTANCE']);res=c[2].selectbox('Resolución POST',['Todas','BREAK','DEFENSE','AMBIGUOUS','UNRESOLVED','UNKNOWN']) if show else 'Todas'
    if kind!='Todas':d=d[d.compression.eq(kind)]
    if side!='Ambas':d=d[d.approach.eq(side)]
    if show and res!='Todas':d=d[d.resolution.eq(res)]
    with st.expander('Filtro experimental de compresión local (solo PRE)'):
        local=st.checkbox('Limitar a retrocesos comparables',False)
        c=st.columns(3);maxspan=c[0].number_input('Duración máxima últimos 4 contactos (min)',min_value=5,value=180,step=15);mingap=c[1].number_input('Separación mínima contactos (min)',min_value=1,value=5);minband=c[2].number_input('Último retroceso / ancho zona mínimo',min_value=0.,value=0.5,step=.25)
        st.caption('Filtro visual provisional, no validado. No altera ni reclasifica la corrida original.')
    if local and not d.empty:
        before_n=len(d);metrics=pd.DataFrame([sequence_metrics(r) for r in d.itertuples()],index=d.index)
        keep=metrics.sequence_minutes.le(maxspan)&metrics.min_gap_minutes.ge(mingap)&metrics.last_vs_band.ge(minband)&d.contact_number.ge(4)
        d=d[keep];st.caption(f'{len(d)} de {before_n} contactos superan el filtro PRE.')
    if d.empty:st.info('Sin contactos para estos filtros');return
    order=st.selectbox('Orden',['close_ms','contact_number','excursion_ratio','range_ratio_10m']+(['break_net_pct','bounce_net_pct'] if show else []));d=d.sort_values(order,ascending=order in ('close_ms','excursion_ratio','range_ratio_10m'))
    cols=['symbol','method','level_tf','close_ms','approach','contact_number','compression','excursion_ratio','room_pct','btc_return_15m','breadth_15m']+(['resolution','break_net_pct','bounce_net_pct'] if show else [])
    table=d[cols].copy();table['close_ms']=pd.to_datetime(table.close_ms,unit='ms',utc=True);st.dataframe(table,use_container_width=True)
    st.download_button('Descargar contactos filtrados',(d if show else d[f.columns]).to_csv(index=False).encode(),'contactos_c62.csv')
    indexed=d.set_index('event_id',drop=False);ids=d.event_id.tolist();eid=st.selectbox('Seleccionar contacto',ids,format_func=lambda v:f"{indexed.loc[v,'symbol']} | {indexed.loc[v,'level_tf']}m | {pd.to_datetime(indexed.loc[v,'close_ms'],unit='ms',utc=True)} | {indexed.loc[v,'compression']}");row=indexed.loc[eid]
    met=sequence_metrics(row);c=st.columns(4)
    c[0].metric('Duración últimos contactos',f"{met['sequence_minutes']:.0f} min")
    c[1].metric('Primer retroceso',f"{met['first_excursion_pct']:.3f}%")
    c[2].metric('Último retroceso',f"{met['last_excursion_pct']:.3f}%")
    c[3].metric('Último / ancho zona',f"{met['last_vs_band']:.2f}x")
    c=st.columns(3);charttf=c[0].selectbox('Velas',[1,3,5,15,30,60,120],index=0);window=c[1].selectbox('Ventana PRE',['Automática (últimos contactos)',120,360,720,1440,2880,10080]);after=c[2].selectbox('POST (min)',[30,60,120,240],index=0)
    before=max(30,int(np.ceil(met['sequence_minutes']))+30) if isinstance(window,str) else window
    c=st.columns(3);level_mode=c[0].selectbox('Horizontales visibles',['Solo foco','Foco + cercanos','Todos (hasta 30)']);volume=c[1].checkbox('Volumen',True);rsi=c[2].checkbox('RSI6',False)
    t=int(row.close_ms);current=atlas[atlas.symbol.eq(row.symbol)&atlas.known_ms.le(t)&atlas.last_ms.gt(t)].copy();focal=atlas[atlas.symbol.eq(row.symbol)&atlas.level_id.eq(row.level_id)&atlas.method.eq(row.method)]
    if level_mode=='Solo foco':current=focal
    else:
        radius=st.slider('Distancia máxima para otras zonas (%)',.25,10.,2.,.25);current=current[(current.center/row.price-1).abs().le(radius/100)]
        if level_mode=='Foco + cercanos':
            current=current[~(current.level_id.eq(row.level_id)&current.method.eq(row.method))];below=current[current.high.lt(row.low)].sort_values('high',ascending=False).head(1);above=current[current.low.gt(row.high)].sort_values('low').head(1);current=pd.concat([below,above])
        else:current=current.assign(dist=(current.center/row.price-1).abs()).sort_values('dist').head(30).drop(columns='dist')
        current=pd.concat([current,focal]).drop_duplicates(['method','level_id'])
    try:
        dataset=Path(m['dataset']);dp=json.loads((dataset/'plan.json').read_text())
        if sha(dataset/'plan.json')!=m['dataset_plan_sha256']:raise ValueError('Dataset plan mismatch')
        g,meta=load_symbol(dataset,dp,row.symbol)
        if meta['sha256']!=m['source_hashes'][row.symbol]:raise ValueError('Dataset hash mismatch')
        st.plotly_chart(chart(g,dp['origin_ms'],row,current,charttf,before,after,show,volume,rsi),use_container_width=True)
        st.caption('Amarillo: horizontal foco congelado al contacto. Azul: esquema de cada retroceso, no trayectoria real ni directriz. Puntos C: intersección de vela 1m con zona, no precio exacto de ejecución. Velas y eventos en hora de cierre UTC. POST oculto por defecto. La geometría original no se modifica.')
        st.dataframe(row[f.columns].to_frame('PRE / al contacto'),use_container_width=True)
        if show:st.dataframe(z[z.event_id.eq(eid)],use_container_width=True)
    except (ValueError,OSError,KeyError) as exc:st.error(str(exc))
