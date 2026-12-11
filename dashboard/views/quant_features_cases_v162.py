"""Resolve a ranking row into the same split-specific cases used in the matrix."""
from inspect import signature

import pandas as pd


def selected_position(st, table, key, label, describe):
    """Keep row identity on client-side sort; use a picker on older Streamlit."""
    if 'on_select' in signature(st.dataframe).parameters:
        event = st.dataframe(table, use_container_width=True, key=key, hide_index=True,
                             on_select='rerun', selection_mode='single-row')
        rows = event['selection']['rows']
        return rows[0] if rows else None
    st.dataframe(table, use_container_width=True)
    return st.selectbox(label, [None, *range(len(table))], key=key + '_picker',
                        format_func=lambda i: 'Elegí una fila' if i is None else describe(i))


def cases_for_row(catalog, rank, manifest, parent, periods, bucket, classify):
    tf, side, h = int(rank['tf']), rank['direction'], int(rank['horizon_min'])
    mask = (catalog.tf.eq(tf) & catalog.direction.eq(side)
            & catalog['cohort_' + rank['profile']].eq(True))
    flag = catalog[rank['pattern']]
    masks = {'YES': flag.eq(1), 'NO': flag.eq(0), 'UNKNOWN': ~flag.isin([0, 1])}
    candidates = catalog.loc[mask & masks[bucket]]
    bounds = {'dev': (parent['calibration_end_ms'], parent['development_end_ms']),
              'check': (parent['development_end_ms'], parent['end_ms'])}
    parts = []
    for period in periods:
        start, end = bounds[period]
        lo, hi = max(start, manifest['start_ms']), min(end, manifest['end_ms'])
        chunk = candidates.loc[candidates.close_ms.gt(lo) & candidates.close_ms.le(hi)].copy()
        chunk['outcome'] = classify(chunk, h, lo, hi)
        chunk['periodo'] = period
        evaluable = chunk.outcome.ne('CENSORED')
        expected = int(rank[f'n_{period}_{bucket}'])
        if evaluable.sum() != expected:
            raise ValueError(f'{period}/{bucket}: matriz {expected}, catálogo {evaluable.sum()} evaluables.')
        if bucket != 'UNKNOWN':
            good = chunk.outcome.eq('GOOD_LOW_ADVERSE').sum()
            if good != int(rank[f'buenos_{period}_{bucket}']):
                raise ValueError(f'{period}/{bucket}: el número de casos buenos difiere de la matriz.')
        parts.append(chunk)
    return pd.concat(parts, ignore_index=True).sort_values(['close_ms','symbol','pair_id'])


def economic_fields(cases,h,fee=4.,slip=1.):
    from dashboard.views.quant_features_ranking_v168c4 import net_return,safe_ratio
    z=cases.copy()
    fields=[f'{k}{a}_{h}' for k in ('mfe','mae','return') for a in ('','_atr')]
    for field in fields:
        if field not in z:z[field]=float('nan')
    z.loc[z.outcome.eq('CENSORED'),fields]=float('nan')
    z['net_est_pct']=net_return(z[f'return_{h}'],z.direction,fee,slip)
    z['excursion_ratio']=safe_ratio(z[f'mfe_{h}'],z[f'mae_{h}'])
    z['economic_result']='Sin dato'
    z.loc[z.net_est_pct.gt(0),'economic_result']='Positivo neto'
    z.loc[z.net_est_pct.lt(0),'economic_result']='Negativo neto'
    z.loc[z.net_est_pct.eq(0),'economic_result']='Neutro neto'
    z['comision_bps']=fee;z['deslizamiento_bps']=slip
    return z


def economic_case_controls(st,cases,h,key,unit='atr',fee_default=4.,slip_default=1.):
    c=st.columns(2)
    fee=c[0].number_input('Comisión por lado (bps)',0.,100.,float(fee_default),.5,key='fee_'+key)
    slip=c[1].number_input('Deslizamiento por lado (bps)',0.,100.,float(slip_default),.5,key='slip_'+key)
    z=economic_fields(cases,h,fee,slip)
    st.caption('Resultado económico = retorno neto estimado al cierre del POST, sin TP/SL ni restricciones de capital. Calidad del recorrido es independiente. MAE se muestra como magnitud positiva.')
    c=st.columns(2)
    economic=c[0].selectbox('Resultado económico',['Todos','Positivo neto','Negativo neto','Neutro neto','Sin dato'],key='econ_'+key)
    suffix=f'_atr_{h}' if unit=='atr' else f'_{h}'
    orders={'Fecha':('close_ms',True),'Mayor retorno neto':('net_est_pct',False),'Mayor retorno bruto':(f'return_{h}',False),'Mayor MFE (%)':(f'mfe_{h}',False),'Menor MAE (%)':(f'mae_{h}',True),'Mayor MFE (ATR)':(f'mfe_atr_{h}',False),'Menor MAE (ATR)':(f'mae_atr_{h}',True),'Mayor MFE/MAE':('excursion_ratio',False),'Mayor tasa de calidad (GOOD primero)':('quality_priority',True)}
    order=c[1].selectbox('Orden de divergencias',list(orders),key='order_'+key)
    if economic!='Todos':z=z[z.economic_result.eq(economic)]
    with st.expander('Filtros económicos y de recorrido'):
        for label,field,op,default in [('Retorno neto mínimo (%)','net_est_pct','ge',0.),('MFE mínimo (%)',f'mfe_{h}','ge',0.),('MAE máximo (%)',f'mae_{h}','le',1.),('Relación MFE/MAE mínima','excursion_ratio','ge',1.)]:
            c=st.columns(2)
            active=c[0].checkbox(label,False,key=field+'_enabled_'+key)
            if active:
                value=c[1].number_input(label,value=default,step=.1,key=field+'_value_'+key)
                z=z[getattr(z[field],op)(value)]
    z=z.assign(quality_priority=z.outcome.ne('GOOD_LOW_ADVERSE').astype(int))
    col,asc=orders[order]
    return z.sort_values(list(dict.fromkeys([col,'close_ms','symbol','pair_id'])),ascending=[asc]+[True]*(len(set([col,'close_ms','symbol','pair_id']))-1),na_position='last').reset_index(drop=True)


def pick_case(st, cases, rank, key):
    h = int(rank['horizon_min'])
    valid = cases[cases.outcome.ne('CENSORED')]
    good = int(valid.outcome.eq('GOOD_LOW_ADVERSE').sum())
    returns = valid[f'return_{h}']
    cols = st.columns(4)
    cols[0].metric('Casos buenos / evaluables', f'{good} / {len(valid)}')
    cols[1].metric('Tasa de buenos', f'{100*good/len(valid):.2f} %' if len(valid) else '—')
    cols[2].metric('Retorno medio por caso', f'{returns.mean():+.3f} %' if len(valid) else '—')
    cols[3].metric('Casos con retorno positivo', f'{returns.gt(0).sum()} / {len(valid)}')
    st.caption(f'{len(cases)-len(valid)} casos censurados. El retorno es el movimiento a favor de '
               'la dirección al horizonte elegido, antes de costes. El capital acumulado depende de '
               'las entradas, los tamaños y el tratamiento de señales simultáneas.')
    outcomes = {'Evaluables': valid, 'Todos, incluidos censurados': cases}
    label = st.selectbox('Casos para abrir', [*outcomes, *sorted(cases.outcome.unique())],
                         key='outcomes_' + key)
    visible = (outcomes[label] if label in outcomes else cases[cases.outcome.eq(label)]).copy()
    visible=economic_case_controls(st,visible,h,'rank_'+key,fee_default=rank.get('comision_bps',4.),slip_default=rank.get('deslizamiento_bps',1.))
    if visible.empty:
        st.info('No hay casos en este grupo.')
        return None
    visible['hora'] = pd.to_datetime(visible.close_ms, unit='ms', utc=True)
    fields = {'symbol':'Activo', 'hora':'Señal UTC', 'periodo':'Período', 'outcome':'Calidad ATR', 'economic_result':'Resultado económico', 'net_est_pct':'Retorno neto estimado (%)',
              f'return_{h}':'Retorno bruto (%)', f'mfe_{h}':'Favorable (%)',
              f'mae_{h}':'Adverso (%)', f'mfe_atr_{h}':'MFE (ATR)', f'mae_atr_{h}':'MAE (ATR)', 'excursion_ratio':'MFE/MAE', 'flow_status':'Cobertura de flujo', 'pair_id':'Par'}
    # An incomplete POST has no eligible realized outcome at this horizon.
    visible.loc[visible.outcome.eq('CENSORED'), [f'return_{h}', f'mfe_{h}', f'mae_{h}']] = float('nan')
    table = visible[list(fields)].rename(columns=fields).reset_index(drop=True)
    st.download_button('Descargar estos casos (CSV)', visible.to_csv(index=False).encode('utf-8-sig'),
                       'casos_de_la_fila.csv')
    st.write('Seleccioná un caso para abrir sus cinco gráficos.')
    from hashlib import sha256
    identity=sha256(visible[['symbol','pair_id','close_ms']].to_csv(index=False).encode()).hexdigest()[:20]
    i = selected_position(st, table, key + label + identity, 'Caso para graficar',
                          lambda n: f"{table.iloc[n]['Activo']} · {table.iloc[n]['Señal UTC']} · {table.iloc[n]['Par']}")
    return None if i is None else visible.iloc[i]
