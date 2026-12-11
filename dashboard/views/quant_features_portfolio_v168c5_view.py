"""Read-only viewer for completed C5 studies; no heavy jobs in Streamlit."""
import json
from pathlib import Path
import pandas as pd
from engine.live.data.quant_features_portfolio_v168c5 import VERSION,sha


def verified_csv(folder,manifest,relative):
    if relative not in manifest['file_hashes']:raise ValueError('Archivo no registrado')
    p=folder/relative
    if sha(p)!=manifest['file_hashes'][relative]:raise ValueError('Hash no coincide: '+relative)
    return pd.read_csv(p)


def render(root):
    import streamlit as st
    root=Path(root).resolve();source_sha=sha(root/'summary.json')
    st.subheader('Automatic Portfolio Optimization · V1.6.8-C.5')
    st.caption('Investigación offline: toda la matriz DEV, finalistas congelados antes de CHECK. CHECK sigue siendo noviembre reutilizado. No es validación independiente. SL mostrado como magnitud positiva; TP=SL=0 es sólo tiempo. DD al cierre; sin funding.')
    studies=[]
    for p in sorted(root.parent.iterdir()):
        if not p.is_dir() or not (p/'summary.json').is_file() or (p/'RUNNING').exists():continue
        try:m=json.loads((p/'summary.json').read_text())
        except (OSError,ValueError):continue
        if m.get('version')==VERSION and m.get('phase')=='COMPLETE' and m.get('source_sha256')==source_sha:studies.append(p)
    if not studies:
        st.info('Todavía no hay corridas C.5 completas para esta fuente. Ejecutá el motor offline en el VPS.');return
    folder=st.selectbox('Corrida de optimización',studies,format_func=lambda p:p.name)
    m=json.loads((folder/'summary.json').read_text())
    st.write(f"DEV: {m['dev_scenarios']:,} escenarios · CHECK: {m['check_scenarios']:,} configuraciones congeladas · {len(m['contexts'])} contextos")
    st.caption(f"Desempate: {m['config']['order']} · Comisión: {m['config']['fee']} bps · Slippage: {m['config']['slip']} bps por lado · Población común de {max(m['horizons'])}m")
    try:z=verified_csv(folder,m,'finalists.csv')
    except (ValueError,OSError,KeyError) as e:st.error(str(e));return
    mode=st.radio('Vista C.5',['Finalistas congelados','Matriz DEV completa','Cobertura'],horizontal=True)
    if mode!='Finalistas congelados':
        ctx=st.selectbox('Contexto',m['contexts'],format_func=lambda x:' · '.join(map(str,x['context'].values())))
        prefix=ctx['folder']+'/'
        if mode=='Cobertura':
            try:st.dataframe(verified_csv(folder,m,prefix+'coverage.csv'),use_container_width=True)
            except (ValueError,OSError) as e:st.error(str(e))
            return
        pats=[x[len(prefix+'dev_'):-len('.csv.gz')] for x in m['file_hashes'] if x.startswith(prefix+'dev_') and x.endswith('.csv.gz')]
        if not pats:st.info('Sin matrices elegibles');return
        pat=st.selectbox('Patrón',pats)
        try:g=verified_csv(folder,m,prefix+'dev_'+pat+'.csv.gz')
        except (ValueError,OSError) as e:st.error(str(e));return
        c=st.columns(2);h=c[0].selectbox('Time Exit',sorted(g.exit_min.unique()));k=c[1].selectbox('Slots',sorted(g.slots.unique()))
        q=g[g.exit_min.eq(h)&g.slots.eq(k)];heat=q[q.tp_pct.gt(0)].pivot(index='tp_pct',columns='sl_pct',values='return_pct')
        st.write('Retorno DEV (%) · TP filas · SL columnas');st.dataframe(heat.round(3),use_container_width=True)
        st.dataframe(q.sort_values('return_pct',ascending=False).round(4),use_container_width=True)
        st.download_button('Descargar matriz DEV del patrón',g.to_csv(index=False).encode(),'c5_dev.csv');return
    if z.empty:st.info('No hay finalistas con los filtros de DEV.');return
    c=st.columns(4)
    for col,field in zip(c,['tf','direction','profile','pattern']):
        v=col.selectbox(field,['Todos',*sorted(z[field].unique())],key='c5_'+field)
        if v!='Todos':z=z[z[field].eq(v)]
    if st.checkbox('Sólo positivos elegibles en ambos',False):z=z[z.positive_both.eq(True)]
    if st.checkbox('Excluir referencias fijas',False):z=z[z.selection.eq('DEV_SELECTED')]
    z=z.copy();z['worst_return_pct']=z[['return_pct_dev','return_pct_check']].min(axis=1,skipna=False)
    metric=st.selectbox('Orden descriptivo',['worst_return_pct','return_pct_dev','return_pct_check','neighbors_positive_fraction','dd_close_pct_check'])
    z=z.sort_values(metric,ascending=metric=='dd_close_pct_check')
    cols=['run','tf','direction','profile','pattern','selection','exit_min','tp_pct','sl_pct','slots','return_pct_dev','return_pct_check','worst_return_pct','dd_close_pct_dev','dd_close_pct_check','trades_dev','trades_check','days_traded_dev','days_traded_check','mean_signal_pct_dev','mean_signal_pct_check','mean_event_pct_dev','mean_event_pct_check','mean_trade_pct_dev','mean_trade_pct_check','omitted_mean_pct_dev','omitted_mean_pct_check','realized_positive_days_dev','realized_positive_days_check','realized_negative_days_dev','realized_negative_days_check','neighbors_positive_fraction','neighbor_worst_pct','positive_both','check_eligible']
    st.dataframe(z[[c for c in cols if c in z]].round(4),use_container_width=True)
    st.download_button('Descargar finalistas filtrados',z.to_csv(index=False).encode('utf-8-sig'),'c5_finalists.csv')
    st.caption('Retorno por instante: cada timestamp pesa igual. Días positivos/negativos: PnL realizado al cierre, no mark-to-market. Ordenar por CHECK es diagnóstico retrospectivo; no altera las reglas congeladas. Los candidatos no elegibles pueden aparecer como referencia, no como estrategias validadas.')
