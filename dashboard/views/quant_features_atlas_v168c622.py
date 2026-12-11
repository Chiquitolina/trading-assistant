"""Read-only C.6.2 atlas: full frozen DEV+CHECK, no level reconstruction.
All ranks and overlap groups here are retrospective visualization aids only.
"""
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_structure_v168c62 import M, bars
from engine.live.data.quant_features_portfolio_v168c5 import sha
from engine.live.data.rsi_market_history_v351 import load_symbol

KEY = ['symbol', 'method', 'level_tf', 'level_id']
COLORS = {'INDEPENDENT': '#e0ac48', 'HLL_NATIVE': '#619fea'}
RANKS = {'Más contactos': ['contacts', 'visible_hours'], 'Mayor duración visible': ['visible_hours', 'contacts'], 'Más recientes': ['known_ms', 'contacts']}


def atlas_window(atlas, contacts, symbol, start, end, methods):
    """All 30m bands overlapping [start,end), including zero-contact bands.
    Contact counts use (start,end] like C.6.2. Lifetime is clipped, never extended.
    """
    if start >= end: raise ValueError('Ventana inválida')
    a = atlas[atlas.symbol.eq(symbol) & atlas.level_tf.eq(30) & atlas.method.isin(methods)].copy()
    if a.duplicated(KEY).any(): raise ValueError('Identidad de horizontal duplicada')
    vals = a[['low','center','high','known_ms','last_ms']].to_numpy(float)
    if not np.isfinite(vals).all() or (a.low<=0).any() or (a.low>a.center).any() or (a.center>a.high).any() or (a.last_ms<a.known_ms).any():
        raise ValueError('Geometría o vigencia inválida en atlas')
    a = a[a.known_ms.lt(end)&a.last_ms.gt(start)&a.last_ms.gt(a.known_ms)].copy()
    a['draw_start_ms'] = a.known_ms.clip(lower=start)
    a['draw_end_ms'] = a.last_ms.clip(upper=end)
    a['visible_hours'] = (a.draw_end_ms-a.draw_start_ms)/(60*M)
    a['width_pct'] = 100*(a.high-a.low)/a.center
    c = contacts[contacts.symbol.eq(symbol)&contacts.level_tf.eq(30)&contacts.method.isin(methods)&contacts.close_ms.gt(start)&contacts.close_ms.le(end)].copy()
    c = c.merge(a[KEY+['known_ms','last_ms']].rename(columns={'known_ms':'birth_check','last_ms':'end_check'}),on=KEY,how='inner',validate='many_to_one')
    if (c.close_ms.le(c.birth_check)|c.close_ms.gt(c.end_check)).any():raise ValueError('Contacto fuera de vigencia')
    c['from_below'] = c.approach.eq('RESISTANCE').astype(int)
    c['from_above'] = c.approach.eq('SUPPORT').astype(int)
    agg = c.groupby(KEY,as_index=False).agg(contacts=('close_ms','nunique'),first_touch_ms=('close_ms','min'),last_touch_ms=('close_ms','max'),resistance_contacts=('from_below','sum'),support_contacts=('from_above','sum'))
    a = a.merge(agg,on=KEY,how='left',validate='one_to_one')
    for k in ['contacts','resistance_contacts','support_contacts']: a[k]=a[k].fillna(0).astype(int)
    a['observed_role'] = np.select([(a.resistance_contacts>0)&(a.support_contacts>0),a.resistance_contacts>0,a.support_contacts>0],['MIXTO','RESISTENCIA','SOPORTE'],default='SIN CONTACTOS')
    return a, c


def overlap_groups(a):
    """Connected components of simultaneous price overlap, not merged bands.
    Transitive groups may include pairs that never directly overlapped.
    """
    a=a.sort_values(['low','known_ms','method','level_id']).reset_index(drop=True).copy()
    n=len(a);p=list(range(n));degree=np.zeros(n,int);cross=np.zeros(n,int)
    def find(i):
        while p[i]!=i:
            p[i]=p[p[i]];i=p[i]
        return i
    low=a.low.to_numpy();high=a.high.to_numpy();t0=a.draw_start_ms.to_numpy();t1=a.draw_end_ms.to_numpy();method=a.method.to_numpy()
    for i in range(n):
        for j in range(i+1,n):
            if low[j]>high[i]:break
            if max(t0[i],t0[j])>=min(t1[i],t1[j]):continue
            p[find(j)]=find(i);degree[i]+=1;degree[j]+=1
            if method[i]!=method[j]:cross[i]+=1;cross[j]+=1
    roots=[find(i) for i in range(n)];ids={r:f'G{k+1:04d}' for k,r in enumerate(dict.fromkeys(roots))}
    a['overlap_group']=[ids[r] for r in roots];a['direct_overlaps']=degree;a['other_method_overlaps']=cross
    a['group_size']=a.groupby('overlap_group')['level_id'].transform('size').astype(int)
    return a


def select_levels(a, rank, mode, limit, min_contacts=0):
    x=a[a.contacts.ge(min_contacts)].sort_values(RANKS[rank]+['method','level_id'],ascending=[False,False,True,True],kind='stable')
    if mode=='Un representante por grupo': x=x.drop_duplicates('overlap_group')
    elif mode=='Top por relevancia descriptiva': x=x.head(limit)
    return x


def atlas_chart(grid, origin, start, end, levels, contacts, *, bands=False, labels=False, focus=None, anchors=False, volume=False):
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots
    a,e=bars(grid,origin,30);use=(e-30*M>=start)&(e<=end);a,e=a[use],e[use]
    dt=lambda v:pd.to_datetime(v,unit='ms',utc=True)
    if not len(e):raise ValueError('No hay intervalos de 30m en la ventana')
    fig=make_subplots(rows=2 if volume else 1,cols=1,shared_xaxes=True,row_heights=[.82,.18] if volume else [1.],vertical_spacing=.04)
    fig.add_trace(go.Candlestick(x=dt(e),open=a[:,0],high=a[:,1],low=a[:,2],close=a[:,3],name='Precio 30m'),row=1,col=1)
    if volume:fig.add_trace(go.Bar(x=dt(e),y=a[:,5],name='Volumen quote',marker_color=np.where(a[:,3]>=a[:,0],'#36a080','#be6363')),row=2,col=1)
    # One batched line per method; None separators prevent connecting distinct bands.
    for method,g in levels.groupby('method',sort=True):
        x=[];y=[];info=[];color=COLORS.get(method,'#929ba8')
        for r in g.itertuples():
            x.extend([dt(r.draw_start_ms),dt(r.draw_end_ms),None]);y.extend([r.center,r.center,None]);s=f'{r.level_id}<br>Origen {r.origin}<br>Contactos ventana: {r.contacts}<br>Confirmación: {dt(r.known_ms)}<br>Fin registrado: {dt(r.last_ms)}<br>Ancho: {r.width_pct:.3f}%'
            info.extend([s,s,None])
            if bands:fig.add_shape(type='rect',x0=dt(r.draw_start_ms),x1=dt(r.draw_end_ms),y0=r.low,y1=r.high,fillcolor=color,opacity=.08,line=dict(width=0),layer='below',row=1,col=1)
        fig.add_trace(go.Scattergl(x=x,y=y,mode='lines',name=method,line=dict(color=color,width=1.4,dash='dash' if method=='HLL_NATIVE' else 'solid'),opacity=.8,customdata=info,hovertemplate='%{customdata}<br>Centro %{y:.8g}<extra></extra>',connectgaps=False),row=1,col=1)
        if labels and not g.empty:
            fig.add_trace(go.Scattergl(x=dt(g.draw_end_ms),y=g.center,mode='text',text=[f'{v.contacts}c' for v in g.itertuples()],textposition='top left',textfont=dict(color=color,size=10),showlegend=False,hoverinfo='skip'),row=1,col=1)
    if focus is not None:
        r=focus
        fig.add_shape(type='rect',x0=dt(r.draw_start_ms),x1=dt(r.draw_end_ms),y0=r.low,y1=r.high,fillcolor='#e6dfb2',opacity=.20,line=dict(color='#e6dfb2',width=1),layer='below',row=1,col=1)
        fig.add_trace(go.Scatter(x=dt([r.draw_start_ms,r.draw_end_ms]),y=[r.center,r.center],mode='lines',name='Nivel seleccionado',line=dict(color='#fff1ad',width=3)),row=1,col=1)
        q=contacts[contacts.method.eq(r.method)&contacts.level_id.eq(r.level_id)]
        # The recorded contact marker is a minute timestamp, not the exact tick price.
        xx=[];yy=[]
        for t in q.close_ms.unique():
            k=(int(t)-origin)//M-1
            if 0<=k<len(grid):
                lo=max(grid[k,2],r.low);hi=min(grid[k,1],r.high)
                if np.isfinite([lo,hi]).all() and lo<=hi:xx.append(dt(t));yy.append((lo+hi)/2)
        fig.add_trace(go.Scatter(x=xx,y=yy,mode='markers',name='Contactos del foco (1m)',marker=dict(color='#e5bd63',size=6),hovertemplate='%{x}<br>Intersección vela/zona %{y:.8g}<extra></extra>'),row=1,col=1)
        if anchors:
            xx=[];yy=[];col=1 if str(r.origin).upper()=='HIGH' else 2
            for t in (r.pivot1_ms,r.pivot2_ms):
                close=int(t)+30*M;idx=np.searchsorted(e,close)
                if idx<len(e) and e[idx]==close and np.isfinite(a[idx,col]):xx.append(dt(close));yy.append(a[idx,col])
            fig.add_trace(go.Scatter(x=xx,y=yy,mode='markers',name='Pivotes ancla (retrospectivos)',marker=dict(symbol='diamond',color='#ffffff',size=8)),row=1,col=1)
    fig.update_layout(height=740 if volume else 650,hovermode='closest',legend=dict(orientation='h'),margin=dict(l=12,r=18,t=20,b=12),uirevision=f'{start}-{end}')
    fig.update_xaxes(range=[dt(start),dt(end)],rangeslider_visible=False)
    return fig, int(np.isfinite(a[:,:4]).all(axis=1).sum()),len(e)


def render_atlas(st,m,atlas,contacts):
    st.subheader('Atlas 15D · Horizontales 30m')
    st.caption('Auditoría retrospectiva de la corrida congelada. Cada horizontal nace en su confirmación y termina en last_ms registrado por C.6.2, no necesariamente una ruptura. Los contactos y rankings de toda la ventana no son variables PRE. No se reconstruyen niveles.')
    c=st.columns(3);symbol=c[0].selectbox('Símbolo del atlas',m['symbols'],key='atlas622_symbol');method=c[1].radio('Método del atlas',['INDEPENDENT','HLL_NATIVE','Ambos'],horizontal=True,key='atlas622_method');period=c[2].selectbox('Ventana del atlas',['15 días DEV + CHECK','DEV','CHECK'],key='atlas622_period')
    b=m['periods'];start=int(b['dev_end'] if period=='CHECK' else b['start']);end=int(b['dev_end'] if period=='DEV' else b['end']);methods=list(COLORS) if method=='Ambos' else [method]
    try:
        a,q=atlas_window(atlas,contacts,symbol,start,end,methods);a=overlap_groups(a)
        dataset=Path(m['dataset']);dp=json.loads((dataset/'plan.json').read_text())
        if sha(dataset/'plan.json')!=m['dataset_plan_sha256']:raise ValueError('Dataset plan mismatch')
        g,meta=load_symbol(dataset,dp,symbol)
        if meta['sha256']!=m['source_hashes'][symbol]:raise ValueError('Dataset hash mismatch')
        c=st.columns(4);c[0].metric('Niveles brutos',len(a));c[1].metric('Con contactos',int(a.contacts.gt(0).sum()));c[2].metric('Con solapamiento',int(a.direct_overlaps.gt(0).sum()));c[3].metric('Grupos (incl. aislados)',a.overlap_group.nunique())
        st.caption(f'{pd.to_datetime(start,unit="ms",utc=True)} → {pd.to_datetime(end,unit="ms",utc=True)} · {(end-start)/(1440*M):.2f} días. Grupos = componentes de solapamiento en precio y tiempo; no niveles fusionados. Pueden encadenarse por transitividad.')
        c=st.columns(3);mode=c[0].selectbox('Niveles a mostrar',['Todos (bruto)','Top por relevancia descriptiva','Un representante por grupo']);rank=c[1].selectbox('Orden descriptivo',list(RANKS));minimum=c[2].number_input('Mínimo contactos en ventana',min_value=0,value=0,step=1)
        limit=st.number_input('Cantidad top',min_value=1,max_value=200,value=15,step=5) if mode=='Top por relevancia descriptiva' else 15
        visible=select_levels(a,rank,mode,limit,minimum)
        c=st.columns(4);bands=c[0].checkbox('Mostrar bandas',False);labels=c[1].checkbox('Etiquetas: nº contactos',False);volume=c[2].checkbox('Volumen 30m',False);anchors=c[3].checkbox('Pivotes del foco',True)
        indexed=visible.reset_index(drop=True);opts=[-1,*indexed.index.tolist()];idx=st.selectbox('Nivel para inspeccionar',opts,format_func=lambda i:'Ninguno' if i==-1 else f"{indexed.loc[i,'method']} | {indexed.loc[i,'center']:.8g} | {indexed.loc[i,'contacts']} contactos | {indexed.loc[i,'level_id']}")
        focus=None if idx==-1 else indexed.loc[idx]
        if labels and len(visible)>100:st.warning('Muchas etiquetas pueden tapar el precio; desactivalas o usá Top.')
        if visible.empty:st.info('No hay niveles con los filtros elegidos. Se mantiene el gráfico de precio.')
        fig,valid,actual=atlas_chart(g,dp['origin_ms'],start,end,visible,q,bands=bands,labels=labels,focus=focus,anchors=anchors,volume=volume)
        expected=max(0,end//(30*M)-((start+30*M-1)//(30*M)))
        st.caption(f'Mostrando {len(visible)} de {len(a)} niveles · Velas completas válidas: {valid}/{expected} esperadas (intervalos disponibles: {actual}). Las velas inválidas se mantienen como huecos. UTC.')
        st.plotly_chart(fig,use_container_width=True)
        if focus is not None:st.dataframe(focus.to_frame('Nivel seleccionado'),use_container_width=True)
        st.caption('Tabla bruta de todos los niveles de la ventana y método, incluso los que no tuvieron contactos. Rol observado por aproximaciones, no por tipo de pivote. El recuento usa los contactos C.6.2, no cada vela que intersecta una banda.')
        table=a.sort_values(RANKS[rank],ascending=False).copy()
        for k in ('known_ms','last_ms','first_touch_ms','last_touch_ms','pivot1_ms','pivot2_ms'):table[k.replace('_ms','_utc')]=pd.to_datetime(table[k],unit='ms',utc=True)
        cols=['method','level_id','origin','center','low','high','width_pct','contacts','support_contacts','resistance_contacts','observed_role','known_utc','last_utc','visible_hours','first_touch_utc','last_touch_utc','overlap_group','group_size','direct_overlaps','other_method_overlaps']
        st.dataframe(table[cols],use_container_width=True)
        st.download_button('Descargar atlas bruto de la ventana (CSV)',table.to_csv(index=False).encode(),'atlas_30m_'+symbol+'.csv')
        if method=='Ambos':
            rows=[]
            for name,k in a.groupby('method'):
                rows.append(dict(método=name,niveles=len(k),con_contactos=int(k.contacts.gt(0).sum()),con_solapamiento_otro_método=int(k.other_method_overlaps.gt(0).sum()),ancho_mediano_pct=k.width_pct.median(),duración_visible_mediana_h=k.visible_hours.median()))
            st.dataframe(pd.DataFrame(rows),use_container_width=True)
            st.caption('Solapamiento geométrico simultáneo, no prueba de calidad ni coincidencia uno a uno.')
    except (ValueError,OSError,KeyError) as exc:st.error(str(exc))
