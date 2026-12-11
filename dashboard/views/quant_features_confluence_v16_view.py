"""All-TF retrospective case explorer and frozen PRE confluence matrix."""
import argparse,sys,json
from math import ceil
from pathlib import Path
import numpy as np
import pandas as pd
import streamlit as st
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from engine.live.data import quant_features_confluence_v16 as core
from engine.live.data.quant_features_confluence_audit_v16 import classify_rows,PROFILES_ALL,OUTCOMES
from engine.live.data.quant_features_geometry_audit_v12 import sha
from engine.live.data.quant_features_orderflow_v15 import requested_days,signature,window
from dashboard.views.quant_features_multirun_view import load_bars
from dashboard.views.quant_features_orderflow_v151_view import read_live_window,comparison_panel,footprint_panel
from dashboard.views.quant_features_confluence_v16_chart import chart

@st.cache_data(max_entries=5,show_spinner=False)
def read_checked(path,digest):
    if sha(path)!=digest:raise ValueError('Hash mismatch '+path)
    return pd.read_csv(path)

@st.cache_data(max_entries=2,show_spinner='Cargando catálogo compacto de todos los activos...')
def read_catalog(root,entries,h):
    cols=['symbol','pair_id','tf','direction','close_ms','entry_ms','flow_status',*['cohort_'+x for x in PROFILES_ALL],*core.PATTERNS,'height_atr','pullback_impulse_pct','speed_ratio','h2_delta_pct','h2_poc_rel','i2_aligned_delta_pct','cvd_h2_minus_h1',*[f'{k}{a}_{h}' for k in ('mfe','mae','return') for a in ('','_atr')]]
    from engine.live.data.quant_features_pre_v165 import NUMERIC
    cols=list(dict.fromkeys([*cols,*NUMERIC]))
    parts=[]
    for rel,digest in entries:
        p=Path(root)/rel
        if sha(p)!=digest:raise ValueError('Hash mismatch '+str(p))
        f=pd.read_csv(p,usecols=lambda k:k in cols)
        if len(f):parts.append(f.reindex(columns=cols))
    return pd.concat(parts,ignore_index=True) if parts else pd.DataFrame(columns=cols)

def main():
    p=argparse.ArgumentParser();p.add_argument('--confluence-run',required=True);a=p.parse_args();root=Path(a.confluence_run).resolve()
    st.set_page_config(page_title='Universal Quant Features V1.6',layout='wide');st.title('Universal Quant Features V1.6 — Multi-Signal Confluence Lab')
    st.caption('Investigación retrospectiva, sin operaciones. PRE causal; POST únicamente para clasificar y evaluar. No prueba rentabilidad.')
    if not (root/'summary.json').exists() or (root/'RUNNING').exists():st.warning('La corrida V1.6 debe estar completa para abrir el catálogo.');return
    m=json.loads((root/'summary.json').read_text());plan=json.loads((root/'plan.json').read_text())
    if m.get('version')!=core.VERSION or m.get('phase')!='COMPLETE' or sha(root/'plan.json')!=m['plan_sha256']:st.error('Manifiesto inválido');return
    mode=st.radio('Vista',['Análisis automático','Visor LONG 3m','Casos buenos / malos','Matriz de confluencias','Cobertura'],horizontal=True)
    ranking_row = None
    if mode=='Análisis automático':
        from dashboard.views.quant_features_ranking_v168c4 import render
        from dashboard.views.quant_features_tp_sl_v163_view import replay_paths
        def load_context(name,h):
            par=next(x for x in m['parents'] if x['name']==name)
            sp=Path(par['path'])/'summary.json'
            if sha(sp)!=par['summary_sha256']:raise ValueError('Padre alterado')
            entries=tuple((f'cases/{name}/{sym}.csv.gz',m['file_hashes'][f'cases/{name}/{sym}.csv.gz']) for sym in m['symbols'])
            return read_catalog(str(root),entries,h),json.loads(sp.read_text())
        matrix_file = 'confluence_matrix.csv'
        digest = m['file_hashes'][matrix_file]
        ranking_row = render(read_checked(str(root/matrix_file),digest), digest+m['plan_sha256'],load_context,m,classify_rows,replay_paths,source_root=root)
        if ranking_row is None:
            return
        par = next(parent for parent in m['parents'] if parent['name'] == ranking_row['run'])
    elif mode=='Visor LONG 3m':
        parents = [v for v in m['parents'] if 3 in json.loads((Path(v['path'])/'summary.json').read_text())['tfs']]
        if not parents:
            st.info('La corrida carece de datos de 3 minutos.')
            return
        par = parents[0] if len(parents)==1 else st.selectbox('Fuente 3m', parents, format_func=lambda v:v['name'])
    else:
        par = st.selectbox('Corrida original', m['parents'], format_func=lambda x:x['name'])
    run = Path(par['path'])
    sp = run/'summary.json'
    if sha(sp)!=par['summary_sha256']:st.error('Padre alterado');return
    s=json.loads(sp.read_text())
    if mode=='Visor LONG 3m':
        from dashboard.views.quant_features_long_view_v166 import strategy_view
        trade = strategy_view(root,m,s,run)
        if trade is not None:
            render_chart(root,m,plan,run,s,trade,3,'LONG',30,ranked=True,trade=trade)
        return
    if ranking_row is not None:
        inspect_rank(root, m, plan, run, s, ranking_row)
        return
    c=st.columns(4);tf=c[0].selectbox('TF',s['tfs'],format_func=lambda x:'1h' if x==60 else f'{x}m');side=c[1].selectbox('Dirección',['LONG','SHORT']);h=c[2].selectbox('Horizonte POST (min)',s['horizons']);profile=c[3].selectbox('Cohorte',list(PROFILES_ALL)+(['RAW (pares solapados)'] if mode=='Casos buenos / malos' else []))
    if mode=='Cobertura':
        z=read_checked(str(root/'coverage.csv'),m['file_hashes']['coverage.csv']);st.dataframe(z[z.run.eq(run.name)&z.tf.eq(tf)],use_container_width=True);return
    if mode=='Matriz de confluencias':
        z=read_checked(str(root/'confluence_matrix.csv'),m['file_hashes']['confluence_matrix.csv']);z=z[z.run.eq(run.name)&z.tf.eq(tf)&z.direction.eq(side)&z.horizon_min.eq(h)&z.profile.eq(profile)]
        st.caption('ATR: bueno MFE ≥1, MAE ≤0.5 y retorno >0; adverso MAE ≥1 y retorno ≤0; sin desarrollo MFE <0.5; resto mixto. YES/NO/UNKNOWN. Lift vs población con patrón conocido; no vs ausentes. Splits originales recortados a fechas con aggTrades. Muestras correlacionadas, no OOS nuevo.')
        if z.empty:st.info('Sin casos evaluables');return
        pat=st.selectbox('Patrón',['Todos',*sorted(z.pattern.unique())]);z=z if pat=='Todos' else z[z.pattern.eq(pat)]
        if st.checkbox('Muestra mínima por fila (≥50 casos / ≥10 activos)',False):z=z[z.sample_ok.eq(True)]
        order=st.selectbox('Orden de matriz',['Patrón','Lift bueno (pp)','Prevalencia en buenos','Prevalencia en adversos','Retorno medio'])
        col={'Patrón':'pattern','Lift bueno (pp)':'good_lift_pp','Prevalencia en buenos':'prevalence_good_low_adverse_pct','Prevalencia en adversos':'prevalence_adverse_pct','Retorno medio':'mean_pct'}[order]
        st.dataframe(z.sort_values(col,ascending=order=='Patrón'),use_container_width=True)
        if pat!='Todos' and len(z):st.bar_chart(z.pivot_table(index='bucket',columns='split',values='good_rate_pct',aggfunc='first'))
        st.download_button('Exportar matriz filtrada',z.to_csv(index=False).encode(),'confluence_v16_matrix.csv');return
    symbol=st.selectbox('Activo',['Todos los activos',*m['symbols']])
    if symbol=='Todos los activos':
        entries=tuple((f'cases/{run.name}/{sym}.csv.gz',m['file_hashes'][f'cases/{run.name}/{sym}.csv.gz']) for sym in m['symbols']);e=read_catalog(str(root),entries,h)
        st.caption('Catálogo compacto de toda la población; el caso individual carga sus atributos completos.')
    else:
        rel=f'cases/{run.name}/{symbol}.csv.gz';e=read_checked(str(root/rel),m['file_hashes'][rel])
    e=e[e.tf.eq(tf)&e.direction.eq(side)].copy()
    if not profile.startswith('RAW'):e=e[e['cohort_'+profile].eq(True)]
    else:st.warning('RAW: pares solapados, no muestra independiente. La matriz usa cohortes congeladas sin duplicar H1/H2.')
    if e.empty:st.info('Sin formaciones en la cohorte');return
    split=st.selectbox('Período',['Completo (descriptivo)','Desarrollo','Comprobación']);l,r=(m['start_ms'],m['end_ms']) if split.startswith('Completo') else (max(m['start_ms'],s['calibration_end_ms']),min(m['end_ms'],s['development_end_ms'])) if split=='Desarrollo' else (max(m['start_ms'],s['development_end_ms']),min(m['end_ms'],s['end_ms']))
    e=e[e.close_ms.gt(l)&e.close_ms.le(r)].copy();unit=st.radio('Unidad de excursiones',['atr','pct'],horizontal=True,format_func=lambda u:'ATR' if u=='atr' else '%')
    c=st.columns(4);good=c[0].number_input('MFE bueno mínimo',min_value=.01,value=1.);safe=c[1].number_input('MAE bueno máximo',min_value=0.,value=.5);weak=c[2].number_input('MFE sin desarrollo (<)',min_value=.01,value=.5);bad=c[3].number_input('MAE adverso mínimo',min_value=.01,value=1.)
    if weak>good or safe>=bad:st.warning('Requiere MFE débil ≤ bueno y MAE bueno < adverso');return
    e['outcome']=classify_rows(e,h,l,r,unit,good,safe,weak,bad);st.write(e.outcome.value_counts().to_dict())
    choice=st.multiselect('Resultado POST',['GOOD_LOW_ADVERSE','NO_FOLLOWTHROUGH','ADVERSE','MIXED','CENSORED'],default=list(OUTCOMES));e=e[e.outcome.isin(choice)]
    pat=st.selectbox('Patrón PRE',['Todos',*core.PATTERNS]);bucket=st.selectbox('Presencia',['Todos','YES','NO','UNKNOWN'])
    if pat!='Todos' and bucket!='Todos':e=e[e[pat].eq(1) if bucket=='YES' else e[pat].eq(0) if bucket=='NO' else ~e[pat].isin([0,1])]
    if st.checkbox('Sólo Base–H2 reconciliados',False):e=e[e.flow_status.eq('OK')]
    from dashboard.views.quant_features_cases_v162 import economic_case_controls
    suffix=f'_atr_{h}' if unit=='atr' else f'_{h}'
    e=economic_case_controls(st,e,h,'raw_'+run.name+str(tf)+side+str(h)+profile,unit=unit)
    st.caption('Selección retrospectiva por resultado. Ocultar POST no convierte la selección en prueba ciega.')
    if not len(e):st.info('Sin coincidencias');return
    cols=['symbol','pair_id','close_ms','outcome','economic_result','net_est_pct','excursion_ratio',*[f'{k}_{h}' for k in ('mfe','mae','return')],*[f'{k}_atr_{h}' for k in ('mfe','mae','return')],'flow_status','p_cvd_div','p_delta_div','p_volume_div','p_footprint_edge_div','p_triple_anchor'];extras=st.multiselect('Atributos adicionales',list(core.PATTERNS)+['height_atr','pullback_impulse_pct','speed_ratio','h2_delta_pct','h2_poc_rel','i2_aligned_delta_pct','cvd_h2_minus_h1'],key='extras');st.dataframe(e[list(dict.fromkeys(cols+extras))],use_container_width=True);st.download_button('Exportar casos y confluencias',e.to_csv(index=False).encode(),'confluence_v16_cases.csv')
    n=st.selectbox('Caso individual',list(range(len(e))),format_func=lambda i:f'{i+1} · {e.symbol.iloc[i]} · {pd.to_datetime(e.close_ms.iloc[i],unit="ms",utc=True)} · {e.outcome.iloc[i]}')
    render_chart(root,m,plan,run,s,e.iloc[n],tf,side,h)

def render_chart(root,m,plan,run,s,selected,tf,side,h,ranked=False,trade=None):
    symbol=str(selected.symbol);rel=f'cases/{run.name}/{symbol}.csv.gz';full=read_checked(str(root/rel),m['file_hashes'][rel]);matches=full[full.pair_id.eq(selected.pair_id)&full.tf.eq(tf)&full.direction.eq(side)&full.close_ms.eq(selected.close_ms)]
    if len(matches) != 1:
        st.error('No se pudo identificar un único par en el catálogo original.')
        return
    row=matches.iloc[0];context=str(row.pair_id)+'_'+str(tf)+'_'+symbol
    # UQ_INSPECTOR_V168C2_HOOK
    from dashboard.views.quant_features_inspector_v168c2 import render as render_uq_inspector
    if not render_uq_inspector(root, m, run, row, selected, h, trade=trade):
        return
    if ranked:
        result_label = selected.outcome if trade is None else f'Salida simulada: {trade.resultado}'
        st.subheader(f'{symbol} · {side} · {tf}m · {result_label}')
        st.caption(f'Cierre de la señal: {pd.to_datetime(selected.close_ms, unit="ms", utc=True)} · Horizonte: {h} min')
    show=st.checkbox('Mostrar POST en los cinco gráficos',ranked,key='v16_post_'+str(ranked)+context);pre=st.slider('Velas PRE',30,200,120);post=st.slider('Velas POST',1,120,min(120, max(1, ceil(h/tf))) if ranked else 60) if show else 0;scale=st.selectbox('Escala de estructuras CVD',core.SCALES,index=1)
    try:
        b,t=load_bars(s['dataset'],symbol,tf,s['source_hashes'][symbol]);lo,hi=window(t,row,show,pre,post);tt=t[lo:hi];days=requested_days(tt[0],tt[-1],tf);sig=signature(m['root'],symbol,days)
        # Live chart must not silently differ from frozen PRE archive availability.
        from engine.live.data.quant_features_orderflow_audit_v14 import archive_snapshot
        arc=archive_snapshot(Path(m['root']),[symbol],days)[symbol]
        if any(d in plan['archives'][symbol] and v!=plan['archives'][symbol][d] for d,v in arc.items()):st.warning('Los archivos actuales difieren del plan congelado. Gráfico no comparable con catálogo; crear una nueva corrida.');return
        strict,direct,diag,q,archives=read_live_window(s['dataset'],symbol,s['source_hashes'][symbol],m['root'],tf,int(tt[0]),int(tt[-1]),sig);comparison_panel(tt,tf,strict,direct,q,'v16_'+context)
        fig,audit,x,levels,markers,post_table=chart(b,t,row,direct,show,pre,post,scale)
        if trade is not None and show:
            from dashboard.views.quant_features_tp_sl_v163_view import overlay_trade
            overlay_trade(fig, trade)
        footprint_panel(fig,b,t,row,show,pre,post,m['root'],'v16_'+context)
        with st.expander('Confluencias congeladas en la detección',expanded=True):st.dataframe(pd.DataFrame({'pattern':core.PATTERNS,'value':[row.get(k) for k in core.PATTERNS]}),use_container_width=True)
        with st.expander('Estructuras y activaciones causales'):st.dataframe(levels,use_container_width=True);st.dataframe(markers,use_container_width=True);st.download_button('Exportar estructuras',levels.to_csv(index=False).encode(),'confluence_v16_structures.csv')
        if show:
            with st.expander('POST: H2 original y extremo anterior',expanded=True):st.dataframe(post_table,use_container_width=True);st.download_button('Exportar reconfirmaciones',post_table.to_csv(index=False).encode(),'confluence_v16_post.csv')
    except Exception as exc:st.error('No se pudo reconstruir la ventana: '+str(exc))
def inspect_rank(root, m, plan, run, parent, rank):
    from dashboard.views.quant_features_cases_v162 import cases_for_row, pick_case
    from dashboard.views.quant_features_confluence_auto_v161 import KEY
    tf, side, h = int(rank.tf), rank.direction, int(rank.horizon_min)
    st.subheader(f"{rank.pattern} · {tf}m {side} · POST {h} min · {rank.profile}")
    period_options = {'Comprobación': ('check',), 'Desarrollo': ('dev',),
                      'Ambos períodos': ('dev','check')}
    controls = st.columns(2)
    period = controls[0].selectbox('Período de los casos', list(period_options),index=1 if rank.get('periodo_ranking')=='dev' else 0,key='rank_period_'+str(rank.get('periodo_ranking','check')))
    buckets = {'Con patrón':'YES', 'Sin patrón':'NO', 'Desconocido':'UNKNOWN'}
    group = controls[1].selectbox('Grupo de casos', list(buckets),index=1 if rank.get('grupo')=='NO' else 0,key='rank_bucket_'+str(rank.get('grupo','YES')))
    entries = tuple((f'cases/{run.name}/{sym}.csv.gz', m['file_hashes'][f'cases/{run.name}/{sym}.csv.gz'])
                    for sym in m['symbols'])
    catalog = read_catalog(str(root), entries, h)
    try:
        cases = cases_for_row(catalog, rank, m, parent, period_options[period], buckets[group], classify_rows)
    except ValueError as exc:
        st.error('El detalle no reconcilia con la matriz: ' + str(exc))
        return
    key = '|'.join([m['plan_sha256'], *(str(rank[k]) for k in KEY), period, group,str(rank.get('comision_bps',4.)),str(rank.get('deslizamiento_bps',1.))])
    if pd.notna(rank.get('account_tp_pct',np.nan)):
        st.caption(f"Configuración del ranking de cuenta: TP {rank.account_tp_pct:g}% · SL {rank.account_sl_pct:g}% · {rank.account_slots} slots · {rank.account_order}. Para auditar el mismo escenario, usá Matriz de ejecución con esos parámetros, el mismo horizonte y un solo período.")
    detail = st.radio('Detalle de la fila', ['Casos y gráficos','Backtest TP/SL 1m','Matriz de ejecución'], horizontal=True)
    if detail != 'Casos y gráficos':
        if detail == 'Matriz de ejecución':
            from dashboard.views.quant_features_execution_v164_view import render_execution as render_backtest
        else:
            from dashboard.views.quant_features_tp_sl_v163_view import render_backtest
        try:
            trade = render_backtest(cases, m, parent, rank, key)
        except (ValueError, OSError) as exc:
            st.error(f'No se pudo reconstruir el backtest: {exc}')
            return
        if trade is not None:
            picked = cases[cases.symbol.eq(trade.symbol) & cases.pair_id.eq(trade.pair_id)
                           & cases.close_ms.eq(trade.close_ms)].iloc[0]
            render_chart(root,m,plan,run,parent,picked,tf,side,int(trade.get("exit_min",h)),ranked=True,trade=trade)
        return
    selected = pick_case(st, cases, rank, key)
    if selected is not None:
        render_chart(root,m,plan,run,parent,selected,tf,side,h,ranked=True)

if __name__=='__main__':main()
