"""V3.3 inspector controls and explicit PRE diagnostics, no persistence."""
from datetime import datetime, timezone
import json
import pandas as pd
import streamlit as st
from engine.live.data.rsi_market_core import TF_MS
from dashboard.views.rsi_market_quality_chart import figure


def stamp(ms):
    return datetime.fromtimestamp(ms/1000,timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')


def render_quality(event,bars,low,high,post=(),key='rsi_quality',exact=True,post_origin='PENDING'):
    step=TF_MS[event['tf']]; earliest=min(min(a['rsi_close_ms'],a['price_close_ms']) for a in event['anchors'])
    max_pre=max(0,(earliest-bars[0]['timestamp']-step)//step)
    st.markdown('### Structural Quality · V3.3.1')
    st.caption('PRE hasta confirmación · contactos originales V3; clasificación geométrica experimental G1, sin score de rentabilidad.')
    from engine.live.data.rsi_market_geometry_v352 import classify, geometry_of, LABELS, VERSION
    g=classify(event,bars) if exact else geometry_of(event)
    st.markdown(f'**Geometría {VERSION}: {LABELS[g["family"]]}**')
    st.caption(('PRE archivado / exacto' if exact else 'Clasificación publicada por scanner (si disponible)') + ' · ' + (', '.join(g['flags']) or 'Sin alertas geométricas de G1'))
    with st.expander('Detalle G1: impulsos, anclajes y confirmación'):
        st.caption('TR14: media de true ranges de 14 velas anteriores al primer anclaje. Umbrales exploratorios: extensión ≥0,5 TR, primer impulso ≥1 TR (10 velas PRE), retroceso de cierres ≥1 TR, recuperación RSI ≥8, prominencia ≥3, desfase ≤1. No usan POST.')
        if g['summary']: st.dataframe(pd.DataFrame([g['summary']]).round(4),hide_index=True,width='stretch')
        if g['segments']: st.dataframe(pd.DataFrame(g['segments']).round(4),hide_index=True,width='stretch')
        if g['contacts']: st.dataframe(pd.DataFrame(g['contacts']).round(4),hide_index=True,width='stretch')
        st.download_button('JSON geometría G1',json.dumps(dict(event_id=event['event_id'],**g),ensure_ascii=False,indent=2).encode(),'rsi_geometry_g1.json','application/json',key=f'{key}_geometry_g1')
    if not exact: st.warning('RSI de fondo recalculado desde el buffer actual: métricas PRE provisionales. Los anclajes publicados no se alteran.')
    a,b,c=st.columns(3)
    pre_count=a.slider('Velas antes del primer anclaje',0,max_pre,min(20,max_pre),key=f'{key}_pre_{max_pre}') if max_pre else 0
    post_count=b.slider('Velas POST visibles',0,len(post),min(30,len(post)),key=f'{key}_post_{len(post)}') if post else 0
    if not post: b.caption('POST oculto o no disponible')
    anchors=c.checkbox('Anclajes originales',True,key=f'{key}_anchors')
    a,b,c=st.columns(3)
    swings=a.checkbox('Todos los pivotes RSI PRE',True,key=f'{key}_swings')
    labels=b.checkbox('Etiquetas HH/LH/HL/LL',True,key=f'{key}_labels',disabled=not anchors)
    band=c.checkbox('Banda de meseta',True,key=f'{key}_band',disabled='PLATEAU' not in event['kind'])
    a,b=st.columns(2)
    extend=a.checkbox('Extender directriz RSI',False,key=f'{key}_extend')
    confirmations=b.checkbox('Confirmación de cada pivote',False,key=f'{key}_confirmations')
    show_rsi=True; post_swings=False; post_structures=True
    if post:
        a,b,c=st.columns(3)
        show_rsi=a.checkbox('Mostrar RSI POST',True,key=f'{key}_rsi_post')
        post_swings=b.checkbox('Pivotes RSI POST',False,key=f'{key}_post_swings',disabled=not show_rsi)
        post_structures=c.checkbox('Estructuras POST',True,key=f'{key}_post_structures',disabled=not show_rsi)
    fig,audit=figure(event,bars,low,high,post=post,pre_count=pre_count,post_count=post_count,anchors=anchors,swings=swings,band=band,extend=extend,labels=labels,confirmations=confirmations,post_rsi=show_rsi,post_swings=post_swings,post_structures=post_structures)
    st.plotly_chart(fig,width='stretch',key=f'{key}_chart')
    st.caption(f'PRE disponible: {max_pre} velas antes del primer anclaje. La banda es min–max de los contactos; la extensión es geométrica, no una predicción. Amarillo: confirmación del evento; gris opcional: confirmaciones individuales.')
    if post and show_rsi:
        from engine.live.data.rsi_market_post_rsi import observations
        from engine.live.data.rsi_market_quality import pre_series
        pre,_=pre_series(event,bars)
        obs=observations(event,pre,post[:post_count],low,high)
        st.caption(f'RSI POST: {post_origin} · {obs["bars"]}/{post_count} velas visibles con RSI continuo. ORIGINAL_SEED = estado del detector; RECONSTRUCTED_VERIFIED = inferido y verificado contra PRE, no RSI original observado.')
        if obs['bars']<post_count: st.warning('RSI POST parcial o no disponible. No se rellena con un nuevo RSI.')
        if obs['bars']:
            with st.expander('Seguimiento estructural POST (horizonte visible)',expanded=True):
                st.caption('Hechos independientes, no señal ni resultado operativo. Ausencia de detección solo hasta el último cierre evaluado. Cruce de directriz solo dentro de [0,100]; invalidación RSI = superar el extremo más fuerte original en sentido adverso. Ruptura precio = cierre más allá del extremo original. Reingreso requiere salida previa del extremo.')
                fields={'trendline_break_ms':'Cruce directriz original','plateau_break_ms':'Cruce banda de meseta','reentry_ms':'Reingreso al extremo','rsi_invalidation_ms':'Invalidación por extremo RSI','adverse_price_close_break_ms':'Ruptura adversa del precio'}
                st.dataframe(pd.DataFrame([{'Hecho':v,'Cierre UTC':stamp(obs[k]) if obs[k] is not None else 'No observado','Velas POST':(obs[k]-event['confirmed_ms'])//step if obs[k] is not None else None} for k,v in fields.items()]),hide_index=True,width='stretch')
                st.write(f'Ya del otro lado de la directriz al confirmar: {obs["trendline_already_beyond_at_confirmation"]} · RSI extremo al confirmar: {obs["extreme_at_confirmation"]} · Mayor permanencia POST en extremo: {obs["longest_post_extreme_run"]} velas')
                st.write(f'Divergencias posteriores: {len(obs["second_divergences"])} · Nuevas zonas RSI: {len(obs["levels"])}')
                if obs['second_divergences']: st.dataframe(pd.DataFrame([dict(event_id=e['event_id'],confirmed=stamp(e['confirmed_ms']),price_change_pct=e['price_change_pct'],rsi_change=e['rsi_change']) for e in obs['second_divergences']]),hide_index=True,width='stretch')
                if obs['levels']: st.dataframe(pd.DataFrame([dict(side=e['side'],low=e['low'],high=e['high'],confirmed=stamp(e['confirmed_ms'])) for e in obs['levels']]),hide_index=True,width='stretch')
                st.download_button('JSON seguimiento estructural visible',json.dumps(dict(version=331,origin=post_origin,thresholds=dict(low=low,high=high),**obs),indent=2).encode(),'rsi_post_structure.json','application/json',key=f'{key}_follow_json')
    summary=audit['summary']
    if summary['anchor_rsi_max_error'] is None or summary['anchor_rsi_max_error']>1e-9 or not summary['all_price_anchors_match']:
        st.warning('Hay anclajes que no coinciden exactamente con la serie visible. Consultá el evento archivado para verificar la evidencia original.')
    def fmt(v,suffix=''):
        return '—' if v is None else f'{v:.3g}{suffix}'
    cols=st.columns(4)
    for c,(label,val) in zip(cols,[('Separación total',f'{summary["span_bars"]} velas'),('Δ RSI / vela',fmt(summary['rsi_points_per_bar'])),('Δ precio / vela',fmt(summary['price_pct_per_rsi_bar'],'%')),('Rango RSI contactos',fmt(summary['rsi_range']))]): c.metric(label,val)
    with st.expander('Métricas PRE y contactos',expanded=True):
        st.dataframe(pd.DataFrame([{'Métrica': k, 'Valor': '—' if v is None else (str(v) if isinstance(v,(bool,int)) else f'{v:.6g}')} for k,v in summary.items()]),hide_index=True,width='stretch')
        contacts=pd.DataFrame(audit['contacts'])
        for k in ('rsi_ms','price_ms','confirmed_ms'): contacts[k]=contacts[k].map(stamp)
        st.dataframe(contacts.round(5),hide_index=True,width='stretch')
        st.dataframe(pd.DataFrame(audit['segments']).round(5),hide_index=True,width='stretch')
        st.caption('Prominencia local: menor amplitud a izquierda/derecha dentro de ±2 velas. Retroceso: profundidad entre dos contactos respecto del extremo menos pronunciado. Extremos: desde el primer pivote RSI hasta confirmación. TR14: promedio simple de 14 true ranges disponibles, no ATR Wilder. Los controles de visualización no modifican estas métricas.')
        st.download_button('JSON auditoría PRE',json.dumps(dict(version=33,event_id=event['event_id'],exact_evidence=exact,thresholds=dict(low=low,high=high),**audit),ensure_ascii=False,indent=2).encode(),'rsi_quality_pre.json','application/json',key=f'{key}_download')
