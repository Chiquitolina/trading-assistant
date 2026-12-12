"""Read-only horizontal audit on existing C.6.2 frozen atlas and source NPZ."""
import json
import gzip
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_horizontal_v168c623 import audit, visit_stats, snapshot, representatives, level_metrics, KEY, TF, M, STATES
from engine.live.data.quant_features_structure_v168c62 import bars
from engine.live.data.quant_features_portfolio_v168c5 import sha
from engine.live.data.rsi_market_history_v351 import load_symbol
from dashboard.views.quant_features_atlas_v168c622 import atlas_window, overlap_groups

COLORS={'ACTIVO':'#39b994','OBSERVACION':'#dbad52','PERDIDO':'#ce6668','DORMIDO':'#7a899f','UNKNOWN':'#9ca3af'}

def intervals(states,levels,start,end):
    """Draw status after its confirmation; no extension past native expiry."""
    rows=[]
    limits=levels.set_index(KEY).last_ms.to_dict()
    for key,g in states.groupby(KEY,sort=False):
        g=g.sort_values('close_ms');last=int(limits[key]);prior=None
        for r in g.itertuples():
            t=int(r.close_ms);stop=min(t+TF,end,last);begin=max(t,start)
            if begin>=stop:continue
            tag=(r.state,r.role)
            if prior is not None and prior['end_ms']==begin and (prior['state'],prior['role'])==tag:
                prior['end_ms']=stop
            else:
                prior=dict(zip(KEY,key),start_ms=begin,end_ms=stop,state=r.state,role=r.role,center=r.center,low=r.low,high=r.high);rows.append(prior)
    return pd.DataFrame(rows,columns=KEY+['start_ms','end_ms','state','role','center','low','high'])


def chart(a,e,levels,states,start,end,show_states,*,bands=False,focus=None,asof=None,selected=None,visits=None,price_zoom=True):
    import plotly.graph_objects as go
    dt=lambda v:pd.to_datetime(v,unit='ms',utc=True)
    mask=(e>start)&(e<=end);b=a[mask];times=e[mask]
    fig=go.Figure(go.Candlestick(x=dt(times),open=b[:,0],high=b[:,1],low=b[:,2],close=b[:,3],name='Precio 30m'))
    x=intervals(states,levels,start,end);x=x[x.state.isin(show_states)]
    if selected is not None:
        # Selected at t; show their actual history up to t, including dormant periods.
        # Selection is as-of, not a claim that they were selected at earlier closes.
        selected_keys=selected[KEY].drop_duplicates()
        x=intervals(states[states.close_ms.le(int(asof))],levels,start,min(end,int(asof)),).merge(selected_keys,on=KEY,how='inner')
    for (state,method),g in x.groupby(['state','method']):
        xx=[];yy=[];labels=[]
        for r in g.itertuples():
            xx.extend([dt(r.start_ms),dt(r.end_ms),None]);yy.extend([r.center,r.center,None]);labels.extend([f'{r.level_id} · {r.role}']*2+[None])
            if bands:fig.add_shape(type='rect',x0=dt(r.start_ms),x1=dt(r.end_ms),y0=r.low,y1=r.high,line_width=0,fillcolor=COLORS[state],opacity=.08,layer='below')
        fig.add_trace(go.Scattergl(x=xx,y=yy,mode='lines',name=f'{state} · {method}',line=dict(color=COLORS[state],dash='dash' if method=='HLL_NATIVE' else 'solid',width=1.5),customdata=labels,hovertemplate='%{customdata}<br>%{y:.8g}<extra></extra>'))
    if focus is not None:
        f=levels[(levels.method==focus[0])&(levels.level_id==focus[1])].iloc[0]
        l=max(start,int(f.known_ms));r=min(end,int(f.last_ms));
        if l<r:fig.add_trace(go.Scatter(x=dt([l,r]),y=[f.center,f.center],mode='lines',name='Foco bruto',line=dict(color='#eee1b3',width=2,dash='dot')))
        if visits is not None:
            q=visits[(visits.method==focus[0])&(visits.level_id==focus[1])&visits.touch_ms.gt(start)&visits.touch_ms.le(end)]
            fig.add_trace(go.Scatter(x=dt(q.touch_ms),y=q.center,mode='markers',name='Contactos (centro de referencia)',marker=dict(color='#e6b450',size=7),hovertemplate='%{x}<extra>Contacto</extra>'))
            for name,col in [('DEFENSE','#39b994'),('BREAK_ACCEPTED','#ce6668'),('TIMEOUT','#8b96a9')]:
                r=q[q.result.eq(name)&q.resolution_ms.notna()&q.resolution_ms.le(end)]
                fig.add_trace(go.Scatter(x=dt(r.resolution_ms),y=r.center,mode='markers',name=name,marker=dict(color=col,symbol='diamond',size=8)))
    if asof is not None:fig.add_vline(x=int(asof),line_dash='dot',line_color='#e4bd65')
    if price_zoom and np.isfinite(b[:,1:3]).any():
        lo=np.nanmin(b[:,2]);hi=np.nanmax(b[:,1]);pad=max((hi-lo)*.07,hi*.002);fig.update_yaxes(range=[lo-pad,hi+pad])
    fig.update_layout(height=680,hovermode='closest',legend=dict(orientation='h'),margin=dict(l=12,r=18,t=20,b=12),xaxis_rangeslider_visible=False);fig.update_xaxes(range=[dt(start),dt(end)])
    return fig


def manual_matches(s,prices,tolerance_pct,methods=('INDEPENDENT','HLL_NATIVE')):
    rows=[]
    for p in prices:
        for method in methods:
            g=s[s.method.eq(method)].copy();g['gap_pct']=100*np.maximum(np.maximum(g.low-p,p-g.high),0)/p
            g=g.sort_values(['gap_pct','distance_atr','level_id']);r=g.iloc[0] if len(g) else None
            rows.append(dict(manual_price=p,method=method,matched=bool(r is not None and r.gap_pct<=tolerance_pct),level_id=r.level_id if r is not None else None,center=r.center if r is not None else np.nan,gap_pct=r.gap_pct if r is not None else np.nan,state=r.state if r is not None else None))
    return pd.DataFrame(rows)


def render_horizontal(st,m,atlas,contacts):
    st.subheader('Auditoría de horizontales · C.6.2.3')
    st.caption('Mismo atlas congelado. Replay común de velas 30m, desde la creación. No recalcula niveles, no modifica C.6.2 ni HLL. Los estados son una hipótesis experimental, no la clasificación nativa HLL.')
    c=st.columns(3);symbol=c[0].selectbox('Símbolo auditoría',m['symbols']);method=c[1].radio('Método auditoría',['Ambos','INDEPENDENT','HLL_NATIVE'],horizontal=True);period=c[2].selectbox('Ventana auditoría',['15 días DEV + CHECK','DEV','CHECK'])
    b=m['periods'];start=int(b['dev_end'] if period=='CHECK' else b['start']);end=int(b['dev_end'] if period=='DEV' else b['end']);methods=['INDEPENDENT','HLL_NATIVE'] if method=='Ambos' else [method]
    c=st.columns(2);near=c[0].number_input('Distancia máxima operativa (ATR 30m)',min_value=.25,max_value=20.,value=2.,step=.25);recent=c[1].number_input('Vigencia de defensa (horas)',min_value=1,max_value=240,value=24,step=1)
    st.caption('ACTIVO: cerca y defensa reciente del lado actual. OBSERVACION: cerca sin esa evidencia. PERDIDO: cerca tras aceptación opuesta, hasta defensa del nuevo lado. DORMIDO: lejos, sin borrar el historial. UNKNOWN: sin datos suficientes. Cruces de cierre no equivalen a rupturas aceptadas.')
    try:
        lv,q=atlas_window(atlas,contacts,symbol,start,end,methods);lv=overlap_groups(lv)
        dataset=Path(m['dataset']);dp=json.loads((dataset/'plan.json').read_text())
        if sha(dataset/'plan.json')!=m['dataset_plan_sha256']:raise ValueError('Dataset plan mismatch')
        grid,meta=load_symbol(dataset,dp,symbol)
        if meta['sha256']!=m['source_hashes'][symbol]:raise ValueError('Dataset hash mismatch')
        a,e=bars(grid,dp['origin_ms'],30);mask=e<=int(b['end']);a,e=a[mask],e[mask]
        @st.cache_data(show_spinner='Auditando horizontales 30m…')
        def cached(a,e,lv,near,recent):return audit(a,e,lv,near,recent*2)
        states,visits,anchors=cached(a,e,lv,near,recent)
        window=states[states.close_ms.ge(start)&states.close_ms.le(end)];stats,v=visit_stats(visits,start,int(b['dev_end']),end)
        metrics=level_metrics(states,start,end);level_table=lv.merge(anchors,on=KEY,validate='one_to_one').merge(metrics,on=KEY,how='left',validate='one_to_one')
        totals=[]
        for name,g in lv.groupby('method'):
            ss=window[window.method.eq(name)];vv=v[v.method.eq(name)];aa=anchors[anchors.method.eq(name)];counts=ss.groupby('close_ms').state.apply(lambda x:x.isin(['ACTIVO','OBSERVACION','PERDIDO']).sum()).reindex(e[(e>=start)&(e<=end)],fill_value=0)
            totals.append(dict(method=name,niveles=len(g),pivotes_verificados=int(aa.anchor_status.eq('VERIFIED').sum()),pivotes_fail=int(aa.anchor_status.eq('FAIL').sum()),pivotes_unknown=int(aa.anchor_status.eq('UNKNOWN').sum()),con_contactos=vv.level_id.nunique(),sin_contactos=len(g)-vv.level_id.nunique(),solapados=int(g.direct_overlaps.gt(0).sum()),cerca_mediana=counts.median(),cerca_max=counts.max(),horas_visibles_mediana=g.visible_hours.median()))
        st.dataframe(pd.DataFrame(totals),use_container_width=True)
        st.caption('Contacto común: dos velas completamente separadas y cierre a ≥0,5 ATR PRE antes de rearmar. Defensa: cierre a ≥0,5 ATR del lado de llegada en las siguientes 4 velas. Ruptura aceptada: dos cierres consecutivos del lado opuesto. Sin resultado: TIMEOUT. Sin cobertura: censurado. No se atribuye la secuencia intravela.')
        view=st.radio('Vista de auditoría',['Mapa dinámico','Foto as-of','Estadísticas','Validación manual'],horizontal=True)
        ts=e[(e>=start)&(e<end)]
        if not len(ts):st.info('Sin velas en ventana');return
        if view in ['Mapa dinámico','Foto as-of']:
            c=st.columns(3);visible=c[0].multiselect('Estados visibles',STATES,default=['ACTIVO','OBSERVACION','PERDIDO']);band=c[1].checkbox('Bandas auditoría',False);zoom=c[2].checkbox('Escala del precio (oculta niveles muy alejados)',True)
            focus=st.selectbox('Horizontal foco auditoría',[None,*list(zip(lv.method,lv.level_id))],format_func=lambda x:'Ninguno' if x is None else ' · '.join(x));selected=None;t=None
            if view=='Foto as-of':
                t=int(st.select_slider('Cierre de referencia',options=ts.tolist(),value=int(ts[-1]),format_func=lambda t:str(pd.to_datetime(t,unit='ms',utc=True))))
                # Show only data up to the selected close; plot snapshot at the next interval.
                snap=snapshot(window,t);snap=snap.merge(lv[KEY+['last_ms']],on=KEY,how='inner');snap=snap[snap.last_ms.gt(t)]
                n=st.number_input('Máximo niveles por rol',min_value=1,max_value=20,value=3);selected=representatives(snap[snap.state.isin(visible)],int(n),include_lost='PERDIDO' in visible);st.dataframe(selected.drop(columns=['last_ms']),use_container_width=True)
                st.caption('Selección por estado y distancia al cierre, sin mirar el futuro. Suprime solapamientos directos sólo para la foto, no fusiona niveles. Se muestra la historia real de los niveles seleccionados hasta el cierre de referencia, incluidos tramos dormidos; no implica que estuvieran seleccionados en cierres anteriores.')
                fig=chart(a[e<=t],e[e<=t],lv,window[window.close_ms.le(t)],start,min(end,t+TF),visible,bands=band,focus=None,asof=t,selected=selected,price_zoom=zoom)
            else:fig=chart(a,e,lv,window,start,end,visible,bands=band,focus=focus,visits=visits,price_zoom=zoom)
            st.plotly_chart(fig,use_container_width=True)
            if focus is not None and view=='Mapa dinámico':st.dataframe(v[(v.method==focus[0])&(v.level_id==focus[1])],use_container_width=True)
        elif view=='Estadísticas':
            st.dataframe(stats,use_container_width=True);st.caption('Estratos por antigüedad y lado: comparar 0–80h para reducir diferencia de TTL. La tasa por instante reduce duplicación pero no demuestra ventaja causal ni significancia.')
            if len(v):
                per=v.groupby(KEY+['result'],observed=True).size().unstack(fill_value=0).reset_index();st.dataframe(level_table.merge(per,on=KEY,how='left'),use_container_width=True)
            else:st.dataframe(level_table,use_container_width=True)
        else:
            t=int(st.select_slider('Fecha de marcación manual (UTC)',options=ts.tolist(),value=int(ts[-1]),format_func=lambda t:str(pd.to_datetime(t,unit='ms',utc=True))))
            st.plotly_chart(chart(a[e<=t],e[e<=t],lv,window,start,t,[],price_zoom=True),use_container_width=True)
            raw=st.text_input('Precios manuales, separados por coma (punto decimal)');tol=st.number_input('Tolerancia adicional (%)',min_value=0.,value=.10,step=.05)
            if raw.strip():
                prices=[float(p.strip()) for p in raw.split(',')];
                if not prices or not np.isfinite(prices).all() or min(prices)<=0:raise ValueError('Precios manuales inválidos')
                snap=snapshot(window,t).merge(lv[KEY+['last_ms']],on=KEY);snap=snap[snap.last_ms.gt(t)];matched=manual_matches(snap,prices,tol,methods);st.dataframe(matched,use_container_width=True);st.download_button('Descargar contraste manual',matched.to_csv(index=False).encode(),f'manual_{symbol}.csv')
            st.caption('Marcar precios mirando sólo velas hasta ese cierre. Se compara cobertura de los niveles manuales, no precisión del detector. No se guardan anotaciones automáticamente.')
        st.download_button('Descargar niveles y pivotes auditados',level_table.to_csv(index=False).encode(),f'levels_{symbol}.csv')
        st.download_button('Descargar contactos y resoluciones 30m',v.to_csv(index=False).encode(),f'visits_{symbol}.csv')
        st.download_button('Descargar estadística de horizontales',stats.to_csv(index=False).encode(),f'stats_{symbol}.csv')
        st.download_button('Descargar estados históricos 30m (CSV gzip)',gzip.compress(window.to_csv(index=False).encode()),f'states_{symbol}.csv.gz')
    except (ValueError,OSError,KeyError) as exc:st.error(str(exc))
