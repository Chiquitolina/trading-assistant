"""Read-only V3.3.2 explorer, explicit retrospective selection."""
import pandas as pd
import streamlit as st
from engine.live.data.rsi_market_behavior import LABELS,coverage,cohort,matches,compare
from engine.live.data.rsi_market_lifecycle import HORIZONS,read_post
from engine.live.data.rsi_market_registry import get_event
from engine.live.data.rsi_market_post_rsi import read_followup
from dashboard.views.rsi_market_quality_view import render_quality


def render_coverage(conn):
    with st.expander('Cobertura real SQLite · V3.3.2',expanded=False):
        data=coverage(conn)
        if not data: st.info('Seguimiento RSI aún no inicializado.'); return
        df=pd.DataFrame(data); df['followup_pct']=100*df.followups/df.total
        st.dataframe(df.round(2),hide_index=True,width='stretch')
        st.caption('queued: faltante o desactualizado respecto al POST precio; no_price_tracking: aún sin seguimiento V3.2. Unavailable no equivale a pendiente. Los lotes Redis no son totales acumulados.')


def render_behavior(conn,start,end,args):
    st.markdown('### Structural Behavior Explorer · V3.3.2')
    st.warning('Selección retrospectiva por POST: no usar como señal conocida al confirmar la divergencia. Para un test operativo habría que medir desde la confirmación de cada comportamiento.')
    st.caption('Hereda fecha, TF, RSI, símbolo, mecanismo y filtros PRE de arriba. Reingreso POST usa 85/15 fijos archivados en V3.3.1, independientemente de los filtros PRE.')
    a,b,c=st.columns(3)
    horizon=a.selectbox('Horizonte de clasificación (velas)',HORIZONS,index=3,key='rsi_bh_h')
    state=b.selectbox('Estado seguimiento',['Todos','COMPLETED','TRACKING','GAP','INCOMPLETE','PENDING'],key='rsi_bh_state')
    origin=c.selectbox('Origen Wilder',['Todos','ORIGINAL_SEED','RECONSTRUCTED_VERIFIED','UNAVAILABLE','PENDING'],key='rsi_bh_origin')
    behaviors=st.multiselect('Comportamientos (orden de selección para secuencia)',list(LABELS),format_func=LABELS.get,key='rsi_bh_behaviors')
    a,b,c=st.columns(3)
    mode=a.selectbox('Combinación',['ALL','ANY','SEQUENCE'],key='rsi_bh_mode')
    wanted=b.selectbox('Resultado',['YES','NO','UNKNOWN','NA'],disabled=mode=='SEQUENCE',key='rsi_bh_wanted')
    full=c.checkbox('Solo horizonte RSI completo',True,key='rsi_bh_full')
    st.caption('YES = observado hasta horizonte; NO = no observado con horizonte completo; UNKNOWN = censurado/sin RSI; NA = no aplica. Secuencia = primeras ocurrencias en orden estricto, sin ordenar empates. Sin cruce no implica directriz defendida.')
    conn.execute('BEGIN')  # consistent read across count, cohort and inspector
    try:
        rows=cohort(conn,start,end,horizon,**args)
        base=[r for r in rows if (state=='Todos' or r['followup_state']==state) and (origin=='Todos' or r['origin']==origin)]
        eligible=[r for r in base if not full or r['horizon_rsi_complete']]
        filtered=[r for r in eligible if matches(r,behaviors,mode,wanted)]
        a,b,c=st.columns(3); a.metric('Cohorte',len(base)); b.metric('Horizonte RSI completo',sum(r['horizon_rsi_complete'] for r in base)); c.metric('Coincidencias',len(filtered))
        if st.checkbox('Comparar frecuencias y resultados POST',False,key='rsi_bh_stats'):
            stats=compare(base,behaviors or list(LABELS),mode=mode if behaviors else None,wanted="YES" if mode=="SEQUENCE" else wanted)
            if stats:
                df=pd.DataFrame(stats); denom=df.groupby(['tf','period','kind','discovery','behavior']).events.transform('sum'); df['frequency_pct']=100*df.events/denom
                st.dataframe(df.round(3),hide_index=True,width='stretch')
                st.download_button('CSV comparaciones',df.to_csv(index=False).encode(),'rsi_behavior_comparisons.csv','text/csv',key='rsi_bh_stats_csv')
            st.caption('Comparación de la cohorte antes del filtro de comportamiento (COMBO = condición conjunta; NA si algún componente no aplica); retornos/MFE/MAE solo YES/NO con horizonte RSI y métrica precio completos. Referencia = confirmación original. Separados por TF, mecanismo y observación tardía; no son operaciones ni inferencia causal.')
        if not filtered: st.info('Sin coincidencias para estos filtros.'); return
        pages=(len(filtered)+99)//100; page=int(st.number_input('Página de comportamientos',1,pages,1,key=f'rsi_bh_page_{pages}'))-1
        chunk=filtered[page*100:(page+1)*100]; df=pd.DataFrame(chunk)
        cols=['symbol','tf','period','kind','followup_state','origin','rsi_bars','sequence',*LABELS,'directional_return','mfe','mae']
        st.dataframe(df[cols].round(3),hide_index=True,width='stretch')
        st.download_button('CSV dataset filtrado completo',pd.DataFrame(filtered).to_csv(index=False).encode(),'rsi_behavior_dataset.csv','text/csv',key='rsi_bh_csv')
        by_id={r['event_id']:r for r in chunk}; ids=list(by_id)
        if st.session_state.get('rsi_bh_event') not in by_id: st.session_state['rsi_bh_event']=ids[0]
        eid=st.selectbox('Inspeccionar coincidencia',ids,format_func=lambda k:f'{by_id[k]["symbol"]} · {by_id[k]["kind"]} · {k[:12]}',key='rsi_bh_event')
        row=by_id[eid]; payload=get_event(conn,eid)
        show=st.checkbox('Mostrar gráfico POST',False,key=f'rsi_bh_show_{eid}')
        post=[]; rsi_origin='PENDING'
        if show:
            _,bars,_=read_post(conn,eid); rsi_origin,series=read_followup(conn,eid,bars); post=(series+bars[len(series):])[:horizon]
            st.write('Secuencia:',row['sequence'] or 'Sin hechos observados')
            st.dataframe(pd.DataFrame([dict(hecho=LABELS[k],estado=row[k],vela=row[k+'_bar'],close_ms=row[k+'_ms']) for k in LABELS]),hide_index=True,width='stretch')
        render_quality(payload['event'],payload['evidence'],15,85,post=post,key='rsi_behavior_quality',exact=True,post_origin=rsi_origin)
    finally:
        conn.rollback()  # read transaction only
