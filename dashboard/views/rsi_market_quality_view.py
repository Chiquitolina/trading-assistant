"""V3.3 inspector controls and explicit PRE diagnostics, no persistence."""
from datetime import datetime, timezone
import json
import pandas as pd
import streamlit as st
from engine.live.data.rsi_market_core import TF_MS
from dashboard.views.rsi_market_quality_chart import figure


def stamp(ms):
    return datetime.fromtimestamp(ms/1000,timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')


def render_quality(event,bars,low,high,post=(),key='rsi_quality',exact=True):
    step=TF_MS[event['tf']]; earliest=min(min(a['rsi_close_ms'],a['price_close_ms']) for a in event['anchors'])
    max_pre=max(0,(earliest-bars[0]['timestamp']-step)//step)
    st.markdown('### Structural Quality · V3.3')
    st.caption('PRE hasta confirmación · etiquetas relativas entre contactos seleccionados, no swings de precio independientes. Sin score ni cambio de detector.')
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
    fig,audit=figure(event,bars,low,high,post=post,pre_count=pre_count,post_count=post_count,anchors=anchors,swings=swings,band=band,extend=extend,labels=labels,confirmations=confirmations)
    st.plotly_chart(fig,width='stretch',key=f'{key}_chart')
    st.caption(f'PRE disponible: {max_pre} velas antes del primer anclaje. La banda es min–max de los contactos; la extensión es geométrica, no una predicción. Amarillo: confirmación del evento; gris opcional: confirmaciones individuales. El RSI POST no se reconstruye.')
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
