"""Persistent zones on the frozen 30m atlas. Read-only, no production changes."""
import json
import gzip
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_zones_v168c624 import audit_registry,evidence,controls,control_stats,ZONE
from engine.live.data.quant_features_horizontal_v168c623 import visit_stats,level_metrics,representatives,TF,KEY,STATES
from engine.live.data.quant_features_structure_v168c62 import bars
from engine.live.data.quant_features_portfolio_v168c5 import sha
from engine.live.data.rsi_market_history_v351 import load_symbol
from dashboard.views.quant_features_horizontal_v168c623_view import manual_matches


def zone_chart(a,e,z,s,v,start,t,*,ids=None,bands=False,focus=None,price_zoom=True,marks=True):
    import plotly.graph_objects as go
    dt=lambda x:pd.to_datetime(x,unit='ms',utc=True)
    mask=(e>start)&(e<=t);b=a[mask];ts=e[mask]
    fig=go.Figure(go.Candlestick(x=dt(ts),open=b[:,0],high=b[:,1],low=b[:,2],close=b[:,3],name='Precio 30m'))
    q=z[z.known_ms.le(t)]
    if ids is not None:q=q[q.level_id.isin(ids)]
    if focus is not None:q=q[q.level_id.eq(focus)]
    snap=s[s.close_ms.eq(t)].set_index('level_id');palette={'SUPPORT':'#39b994','RESISTANCE':'#d27978','UNKNOWN':'#8799af'}
    seen=set()
    for r in q.itertuples():
        begin=max(start,int(r.known_ms));end=min(t,int(r.last_ms));
        if begin>=end:continue
        # Fixed seed geometry. Color is neutral; current role only in tooltip.
        role=snap.loc[r.level_id,'role'] if r.level_id in snap.index else 'UNKNOWN';state=snap.loc[r.level_id,'state'] if r.level_id in snap.index else 'UNKNOWN'
        color='#dfb35d' if focus else '#8fa5be';name='Zona foco' if focus else 'Zona persistente'
        fig.add_trace(go.Scatter(x=dt([begin,end]),y=[r.center,r.center],mode='lines',line=dict(color=color,width=2 if focus else 1.25),name=name,showlegend=name not in seen,hovertemplate=f'{r.level_id}<br>Rol al corte: {role}<br>Estado al corte: {state}<br>Centro %{{y:.8g}}<extra></extra>'));seen.add(name)
        if bands:fig.add_shape(type='rect',x0=dt(begin),x1=dt(end),y0=r.low,y1=r.high,fillcolor=color,opacity=.11,line_width=0,layer='below')
    if marks and focus is not None:
        x=v[v.level_id.eq(focus)&v.touch_ms.gt(start)&v.touch_ms.le(t)]
        # POST outcome only shown at resolution close, never at touch.
        px=[];py=[]
        for r in x.itertuples():
            i=int(np.searchsorted(e,r.touch_ms))
            if i<len(e) and e[i]==r.touch_ms:
                lo=max(a[i,2],r.low);hi=min(a[i,1],r.high)
                if lo<=hi:px.append(r.touch_ms);py.append(hi if r.approach=='SUPPORT' else lo)
        fig.add_trace(go.Scatter(x=dt(px),y=py,mode='markers',name='Contacto',marker=dict(color='#dfb35d',size=8)))
        for result,color in [('DEFENSE','#39b994'),('BREAK_ACCEPTED','#d27978'),('TIMEOUT','#8799af')]:
            y=x[x.result.eq(result)&x.resolution_ms.notna()&x.resolution_ms.le(t)]
            fig.add_trace(go.Scatter(x=dt(y.resolution_ms),y=y.center,mode='markers',name=result,marker=dict(color=color,symbol='diamond',size=8)))
    if price_zoom and len(b) and np.isfinite(b[:,1:3]).any():
        lo=np.nanmin(b[:,2]);hi=np.nanmax(b[:,1]);pad=max((hi-lo)*.06,hi*.002);fig.update_yaxes(range=[lo-pad,hi+pad])
    fig.update_layout(height=690,hovermode='closest',xaxis_rangeslider_visible=False,legend=dict(orientation='h'),margin=dict(l=10,r=12,t=20,b=12));fig.update_xaxes(range=dt([start,t]));return fig


def snapshot_table(s,m,t):
    q=s[s.close_ms.eq(t)].copy();return q.merge(evidence(m,t),on='level_id',how='left',validate='one_to_one')


def render_zones(st,m,atlas):
    st.subheader('Zonas estructurales persistentes · C.6.2.4')
    st.caption('Hipótesis experimental: geometría fija desde el primer nivel confirmado. Nuevas evidencias se incorporan causalmente; el estado no elimina la zona. No modifica HLL ni los contactos de C.6.2.')
    c=st.columns(3);sym=c[0].selectbox('Símbolo zonas',m['symbols']);method=c[1].radio('Origen de evidencias',['Ambos','INDEPENDENT','HLL_NATIVE'],horizontal=True);cap=c[2].number_input('Anchura máxima de unión (%)',min_value=.1,max_value=2.,value=.5,step=.05)
    st.caption('Se exige intersección común de todas las bandas y unión acotada. Semilla ancha: se conserva sola y se identifica. La banda operativa es la semilla fija, no la unión; no se extiende la geometría al añadir miembros. Memoria de zona hasta fin del histórico, incluso tras caducar sus fuentes; los gaps reinician evidencia operativa.')
    b=m['periods'];start,dev,end=map(int,[b['start'],b['dev_end'],b['end']]);methods=['INDEPENDENT','HLL_NATIVE'] if method=='Ambos' else [method]
    try:
        # All historical births, including levels expired before DEV. No window-dependent registry.
        lv=atlas[atlas.symbol.eq(sym)&atlas.level_tf.eq(30)&atlas.method.isin(methods)&atlas.known_ms.le(end)].copy()
        dataset=Path(m['dataset']);dp=json.loads((dataset/'plan.json').read_text())
        if sha(dataset/'plan.json')!=m['dataset_plan_sha256']:raise ValueError('Dataset plan mismatch')
        grid,meta=load_symbol(dataset,dp,sym)
        if meta['sha256']!=m['source_hashes'][sym]:raise ValueError('Dataset hash mismatch')
        a,e=bars(grid,dp['origin_ms'],30);mask=e<=end;a,e=a[mask],e[mask]
        @st.cache_data(show_spinner='Construyendo zonas y replay 30m…')
        def cached(a,e,lv,end,cap):return audit_registry(a,e,lv,end,cap)
        z,mem,s,v,anchors=cached(a,e,lv,end,cap)
        if z.empty:st.info('Sin niveles con pivotes verificados');return
        c=st.columns(4);c[0].metric('Niveles físicos históricos',len(lv));c[1].metric('Verificados incluidos',len(mem));c[2].metric('Zonas persistentes',len(z));c[3].metric('Semillas anchas',int(z.wide_seed.sum()))
        view=st.radio('Vista de zonas',['Foto as-of','Atlas persistente 15D','Estadísticas y control','Validación manual'],horizontal=True)
        ts=e[(e>start)&(e<=end)]
        if not len(ts):st.info('Sin velas');return
        if view in ('Foto as-of','Atlas persistente 15D','Validación manual'):
            t=int(st.select_slider('Cierre de referencia UTC',options=ts.tolist(),value=int(ts[-1]),format_func=lambda x:str(pd.to_datetime(x,unit='ms',utc=True)))) if view!='Atlas persistente 15D' else int(ts[-1])
            q=snapshot_table(s,mem,t);c=st.columns(3);near=c[0].number_input('Distancia máxima al cierre (ATR)',min_value=.25,value=4.,step=.25);band=c[1].checkbox('Mostrar bandas',False);zoom=c[2].checkbox('Escala del precio',True)
            if view=='Validación manual':
                st.plotly_chart(zone_chart(a,e,z,s,v,start,t,ids=[],price_zoom=zoom),use_container_width=True)
                raw=st.text_input('Precios manuales separados por coma (punto decimal)');tol=st.number_input('Tolerancia adicional (%)',min_value=0.,value=.1,step=.05)
                if raw.strip():
                    prices=[float(x.strip()) for x in raw.split(',')]
                    if not np.isfinite(prices).all() or min(prices)<=0:raise ValueError('Precios inválidos')
                    table=manual_matches(q,prices,tol,(ZONE,));st.dataframe(table,use_container_width=True);st.download_button('Descargar contraste manual de zonas',table.to_csv(index=False).encode(),f'manual_zones_{sym}.csv')
                return
            mode=st.radio('Zonas visibles',['Cercanas sin solapamiento','Todas las cercanas','Todas (bruto)'],horizontal=True,index=0 if view=='Foto as-of' else 2)
            states=st.multiselect('Estados al cierre de referencia',STATES,default=STATES)
            if mode!='Todas (bruto)':q=q[q.distance_atr.le(near)]
            q=q[q.state.isin(states)]
            if mode=='Cercanas sin solapamiento':
                # A current snapshot may show old/dormant zones near within a larger threshold.
                # Greedy suppression by current evidence, no historical modification.
                n=st.number_input('Máximo por rol',min_value=1,max_value=20,value=3);chosen=[]
                q=q.assign(priority=q.state.map({'ACTIVO':0,'OBSERVACION':1,'PERDIDO':2,'DORMIDO':3,'UNKNOWN':4})).sort_values(['priority','distance_atr','physical_pivots','level_id'],ascending=[True,True,False,True]);idx=[]
                for _,g in q.groupby('role'):
                    keep=[]
                    for r in g.itertuples():
                        if any(max(r.low,k.low)<=min(r.high,k.high) for k in keep):continue
                        keep.append(r);idx.append(r.Index)
                        if len(keep)>=n:break
                q=q.loc[idx].drop(columns='priority')
            st.dataframe(q[['level_id','center','low','high','state','role','distance_atr','members','physical_pivots','methods','source_active','contacts_pre','defenses_pre','flips_pre']],use_container_width=True)
            focus=st.selectbox('Zona foco',[None,*q.level_id.tolist()],format_func=lambda x:'Ninguna' if x is None else x)
            st.caption('Líneas persistentes desde confirmación hasta corte. Selección al corte, no una afirmación de selección en cierres anteriores. Rol/estado del corte en tabla; no se recolorea el pasado. Atlas bruto conserva memoria aun cuando la fuente caduque.')
            st.plotly_chart(zone_chart(a,e,z,s,v,start,t,ids=q.level_id.tolist(),bands=band,focus=focus,price_zoom=zoom),use_container_width=True)
            if focus is not None:
                history=mem[mem.zone_id.eq(focus)&mem.joined_ms.le(t)].copy()
                history['source_last_ms']=history.source_last_ms.where(history.source_last_ms.le(t))
                st.dataframe(history,use_container_width=True)
                # Mask unresolved-at-cut outcomes and their resolution dates.
                hist=v[v.level_id.eq(focus)&v.touch_ms.le(t)].copy();pending=hist.resolution_ms.isna()|hist.resolution_ms.gt(t)|hist.result.eq('CENSORED_END');hist.loc[pending,'result']='PENDING_OR_CENSORED';hist.loc[pending,'resolution_ms']=np.nan;st.dataframe(hist,use_container_width=True)
        else:
            stats,vis=visit_stats(v,start,dev,end);st.dataframe(stats,use_container_width=True)
            st.caption('Contactos re-evaluados una vez por zona fija; no suma los contactos de sus miembros. Zonas distintas todavía pueden coincidir en una vela. Tasa por instante no es independencia estadística.')
            st.dataframe(level_metrics(s,start,end),use_container_width=True)
            if st.checkbox('Calcular control emparejado exploratorio',True):
                @st.cache_data(show_spinner='Emparejando controles…')
                def ctrl(a,e,z,v,start,dev,end):return controls(a,e,z,v,start,dev,end)
                p=ctrl(a,e,z,v,start,dev,end);st.dataframe(control_stats(p),use_container_width=True)
                st.caption('Control en cierre anterior del mismo período, lado, distancia al borde y ancho en ATR iguales; dos velas separadas y sin solapamiento con zona conocida. No se elige según resultado. NO_TOUCH y NO_MATCH explícitos. Comparación de defensa sólo en pares evaluables tocados; retrospectiva, no prueba inferencial ni aleatorizada.')
                st.download_button('Descargar controles',p.to_csv(index=False).encode(),f'zone_controls_{sym}.csv')
            st.download_button('Descargar estadísticas de zonas',stats.to_csv(index=False).encode(),f'zone_stats_{sym}.csv')
            st.download_button('Descargar contactos de zonas',vis.to_csv(index=False).encode(),f'zone_visits_{sym}.csv')
        st.download_button('Descargar registro completo de zonas',z.to_csv(index=False).encode(),f'zones_{sym}.csv')
        st.download_button('Descargar membresía histórica',mem.to_csv(index=False).encode(),f'zone_members_{sym}.csv')
        st.download_button('Descargar auditoría de pivotes originales',anchors.to_csv(index=False).encode(),f'zone_anchors_{sym}.csv')
        st.download_button('Descargar estados históricos (gzip)',gzip.compress(s.to_csv(index=False).encode()),f'zone_states_{sym}.csv.gz')
    except (ValueError,OSError,KeyError) as exc:st.error(str(exc))
