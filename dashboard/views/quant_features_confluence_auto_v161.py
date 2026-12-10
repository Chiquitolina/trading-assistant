"""Descriptive comparisons of all frozen V1.6 matrix cells."""
import numpy as np
import pandas as pd

CONTEXT = ['run', 'tf', 'direction', 'profile', 'horizon_min']
KEY = [*CONTEXT, 'pattern']
PERIODS = ('dev', 'check')
BUCKETS = ('YES', 'NO', 'UNKNOWN')
UP = 'Mayor tasa de buenos en ambos períodos'
DOWN = 'Menor tasa de buenos en ambos períodos'
VARIABLE = 'Cambio de signo o diferencia nula'
SMALL = 'Muestra insuficiente'
MISSING = 'Comparación incompleta'


def compare_matrix(matrix):
    """One row per pattern and context. Never pool periods or overlapping cohorts."""
    counts = ['evaluable', 'assets', 'good_low_adverse', 'adverse']
    source = matrix.loc[matrix['pattern'].ne('BASELINE'),
                        KEY + ['split', 'bucket', *counts]].copy()
    if source.empty:
        return pd.DataFrame()
    if not source['bucket'].isin(BUCKETS).all() or not source['split'].isin(PERIODS).all():
        raise ValueError('La matriz contiene períodos o grupos desconocidos.')
    indexed = source.set_index(KEY + ['split', 'bucket'])
    if not indexed.index.is_unique:
        raise ValueError('Hay filas duplicadas para el mismo patrón, contexto, período y grupo.')
    wide = indexed.unstack(['split', 'bucket'])
    result = {}
    covered = pd.Series(True, index=wide.index)
    sufficient = covered.copy()
    for period in PERIODS:
        totals = {}
        for bucket in BUCKETS:
            def count(field):
                series = wide.get((field, period, bucket))
                return series.fillna(0) if series is not None else pd.Series(0, index=wide.index)

            n = count('evaluable')
            totals[bucket] = n
            result[f'n_{period}_{bucket}'] = n.astype(int)
            if bucket == 'UNKNOWN':
                continue
            assets = count('assets')
            good = count('good_low_adverse')
            result[f'activos_{period}_{bucket}'] = assets.astype(int)
            result[f'buenos_{period}_{bucket}'] = good.astype(int)
            result[f'buenos_pct_{period}_{bucket}'] = good.mul(100).div(n.where(n.gt(0)))
            result[f'adversos_pct_{period}_{bucket}'] = count('adverse').mul(100).div(n.where(n.gt(0)))
            covered &= n.gt(0)
            sufficient &= n.ge(50) & assets.ge(10)
        total = sum(totals.values())
        result[f'desconocido_pct_{period}'] = totals['UNKNOWN'].mul(100).div(total.where(total.gt(0)))
        for metric in ['buenos', 'adversos']:
            result[f'dif_{metric}_{period}_pp'] = (
                result[f'{metric}_pct_{period}_YES'] - result[f'{metric}_pct_{period}_NO'])
    dev, check = (result[f'dif_buenos_{p}_pp'] for p in PERIODS)
    both_up = dev.gt(0) & check.gt(0)
    both_down = dev.lt(0) & check.lt(0)
    result['lectura'] = np.select([~covered, ~sufficient, both_up, both_down],
                                  [MISSING, SMALL, UP, DOWN], default=VARIABLE)
    result['magnitud_comun_pp'] = np.minimum(dev.abs(), check.abs()).where(
        sufficient & (both_up | both_down))
    return pd.DataFrame(result, index=wide.index).reset_index().sort_values(
        ['magnitud_comun_pp', *KEY], ascending=[False] + [True] * len(KEY),
        na_position='last', ignore_index=True)


def render(matrix, scope):
    from dashboard.views.quant_features_cases_v162 import selected_position
    import streamlit as st

    st.subheader('Análisis automático de confluencias')
    ranking = compare_matrix(matrix)
    if ranking.empty:
        st.info('La matriz de esta corrida no contiene patrones.')
        return
    st.write('Cada fila compara una divergencia con y sin un patrón PRE en la misma '
             'corrida, temporalidad, dirección, cohorte y horizonte. Se recorren todos los patrones disponibles.')
    metrics = st.columns(3)
    metrics[0].metric('Patrones', ranking.pattern.nunique())
    metrics[1].metric('Comparaciones', len(ranking))
    metrics[2].metric('Comparaciones con muestra suficiente',
                      int((~ranking.lectura.isin([SMALL, MISSING])).sum()))
    st.caption('Diferencia en puntos porcentuales = tasa de buenos con patrón menos tasa sin patrón. '
               'Bueno requiere MFE ≥ 1 ATR, MAE ≤ 0,5 ATR y retorno positivo. '
               'Se exigen 50 casos evaluables y 10 activos en cada grupo conocido de ambos períodos '
               'para ordenar los resultados. UNKNOWN se informa por separado.')
    columns = [*KEY, 'dif_buenos_dev_pp', 'dif_buenos_check_pp', 'buenos_pct_check_YES',
               'buenos_pct_check_NO', 'n_check_YES', 'n_check_NO', 'desconocido_pct_check',
               'dif_adversos_check_pp']
    labels = ['Corrida', 'TF (min)', 'Dirección', 'Cohorte', 'POST (min)', 'Patrón',
              'Dif. buenos desarrollo (pp)', 'Dif. buenos comprobación (pp)', 'Buenos con patrón (%)',
              'Buenos sin patrón (%)', 'Casos con patrón', 'Casos sin patrón', 'Desconocidos (%)',
              'Dif. adversos comprobación (pp)']
    st.caption('Los dos primeros grupos se ordenan por la menor diferencia absoluta de los dos períodos. '
               'Se muestran asociaciones descriptivas. Los contextos se solapan y explorar muchos patrones '
               'puede producir diferencias por azar.')
    totals = ranking.lectura.value_counts()
    category = st.selectbox('Grupo del ranking', [UP, DOWN, VARIABLE, SMALL, MISSING],
                            format_func=lambda name: f'{name} ({totals.get(name, 0)})')
    group = ranking[ranking.lectura.eq(category)].reset_index(drop=True)
    selected = None
    if group.empty:
        st.info('Sin comparaciones en este grupo.')
    else:
        table = group[columns].set_axis(labels, axis=1).round(2)
        table.insert(6, 'Buenos con patrón (casos)', group.buenos_check_YES)
        st.write('Seleccioná una fila para ver sus casos. Las cantidades en la tabla corresponden a comprobación.')
        idx = selected_position(st, table, 'rank_' + scope + category, 'Comparación para abrir',
                                lambda i: ' · '.join(str(group.iloc[i][k]) for k in KEY))
        if idx is not None:
            selected = group.iloc[idx]
    st.download_button('Descargar todas las comparaciones (CSV)',
                       ranking.to_csv(index=False).encode('utf-8-sig'), 'confluencias_automaticas.csv')
    return selected
