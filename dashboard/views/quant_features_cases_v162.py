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
    if visible.empty:
        st.info('No hay casos en este grupo.')
        return None
    visible['hora'] = pd.to_datetime(visible.close_ms, unit='ms', utc=True)
    fields = {'symbol':'Activo', 'hora':'Señal UTC', 'periodo':'Período', 'outcome':'Resultado',
              f'return_{h}':'Retorno bruto (%)', f'mfe_{h}':'Favorable (%)',
              f'mae_{h}':'Adverso (%)', 'flow_status':'Cobertura de flujo', 'pair_id':'Par'}
    # An incomplete POST has no eligible realized outcome at this horizon.
    visible.loc[visible.outcome.eq('CENSORED'), [f'return_{h}', f'mfe_{h}', f'mae_{h}']] = float('nan')
    table = visible[list(fields)].rename(columns=fields).reset_index(drop=True)
    st.download_button('Descargar estos casos (CSV)', table.to_csv(index=False).encode('utf-8-sig'),
                       'casos_de_la_fila.csv')
    st.write('Seleccioná un caso para abrir sus cinco gráficos.')
    i = selected_position(st, table, key + label, 'Caso para graficar',
                          lambda n: f"{table.iloc[n]['Activo']} · {table.iloc[n]['Señal UTC']} · {table.iloc[n]['Par']}")
    return None if i is None else visible.iloc[i]
