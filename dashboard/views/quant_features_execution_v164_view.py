"""Automatic account-level experiment for one PRE selection."""
import pandas as pd
import streamlit as st

from dashboard.views.quant_features_cases_v162 import selected_position
from dashboard.views.quant_features_tp_sl_v163_view import replay_paths
from engine.live.data.quant_features_tp_sl_v163 import ID, execute
from engine.live.data.quant_features_execution_v164 import (
    ORDERS, Executions, at_horizon, entry_orders, scenario_grid,
)

DIMS = ['exit_min','tp_pct','sl_pct','posiciones','desempate','unica_por_simbolo']
METRICS = ['retorno_cuenta_pct','drawdown_cierres_pct','operaciones','senales','pico_posiciones',
           'sin_cupo','simbolo_ocupado','positivos_pct','TP','SL','tiempo','ambiguos']


@st.cache_data(max_entries=2, show_spinner='Calculando las cuentas de la matriz…')
def scan(dataset, hashes, cases, settings, period_end):
    hs, targets, stops, capacities, orders, restrictions, fee, slip = settings
    paths = replay_paths(dataset,hashes,cases,max(hs),0.25,period_end,hs)
    table = scenario_grid(paths,hs,targets,stops,capacities,orders,restrictions,fee,slip)
    return table,paths.excluded


def render_execution(cases, manifest, parent, rank, key):
    st.subheader('Matriz automática de ejecución')
    st.caption('Todas las configuraciones usan las mismas señales con velas de 1m completas hasta la '
               'mayor salida elegida dentro de cada período. Se conserva la entrada original. '
               'TP y SL pueden cerrar antes del límite de tiempo; un doble toque ambiguo se asigna al SL.')
    if cases.empty:
        st.info('No hay señales en el grupo elegido.')
        return None
    h = int(rank.horizon_min)
    default_h = sorted({5,15,30,60,h}) if int(rank.tf)<60 else sorted({60,240,480,1440,h})
    choices = sorted(set(default_h+[5,10,15,30,45,60,90,120,240,480,1440]))
    levels = [i/4 for i in range(1,21)]
    with st.form('exec_form_'+key):
        hs = st.multiselect('Límites de salida (min)',choices,default=default_h)
        col = st.columns(2)
        targets = col[0].multiselect('TP (%)',levels,default=[0.5,1.,2.])
        stops = col[1].multiselect('Distancias del SL (%)',levels,default=[0.5,1.,2.])
        capacities = st.multiselect('Máximo de posiciones simultáneas',[1,2,3,4,5,8,10,16],default=[1,2,4,8])
        orders = st.multiselect('Desempates al mismo minuto',list(ORDERS),default=list(ORDERS))
        restrictions = st.multiselect('Exposición por símbolo',['Permitir repetir','Una posición por símbolo'],
                                      default=['Permitir repetir'])
        col = st.columns(2)
        fee = col[0].number_input('Comisión por lado (bps)',0.,100.,4.,0.5)
        slip = col[1].number_input('Deslizamiento por lado (bps)',0.,100.,1.,0.5)
        submitted = st.form_submit_button('Calcular matriz de ejecución')
    settings_key = 'v164_settings_'+key
    if submitted:
        if not all([hs,targets,stops,capacities,orders,restrictions]):
            st.warning('Elegí al menos un valor en cada dimensión.')
            return None
        st.session_state[settings_key] = (tuple(sorted(hs)),tuple(sorted(targets)),tuple(sorted(stops)),
                                         tuple(sorted(capacities)),tuple(orders),
                                         tuple(v=='Una posición por símbolo' for v in restrictions),fee,slip)
    if settings_key not in st.session_state:
        return None
    settings = st.session_state[settings_key]
    hs,targets,stops,capacities,orders,restrictions,fee,slip = settings
    data = cases[ID].reset_index(drop=True)
    end = dict(dev=min(manifest['end_ms'],parent['development_end_ms']),
               check=min(manifest['end_ms'],parent['end_ms']))
    result,excluded = scan(parent['dataset'],parent['source_hashes'],data,settings,end)
    st.write(f'{len(result)} escenarios · {len(data)-len(excluded)} señales comparables de {len(data)} · '
             f'{fee:g} bps de comisión y {slip:g} bps de deslizamiento por lado.')
    if not excluded.empty:
        with st.expander(f'Señales excluidas de la muestra común ({len(excluded)})'):
            st.dataframe(excluded,use_container_width=True)
    if len(excluded)==len(data):
        return None
    st.caption('Cada cuenta empieza en 100 y divide su capital en partes iguales entre los cupos. '
               'Cada cupo reinvierte su propio saldo tras la vela de salida. Se reutiliza primero el '
               'cupo libre más antiguo. Sin apalancamiento ni funding. Drawdown medido al liquidar '
               'posiciones, sin valoración intravela. El sorteo fijo solo altera empates.')
    st.write('Sensibilidad al desempate · retorno de cuenta (%)')
    summary = (result.groupby([c for c in DIMS if c!='desempate'],as_index=False)
               .agg(peor_desempate_pct=('retorno_cuenta_pct','min'),mediana_pct=('retorno_cuenta_pct','median'),
                    mejor_desempate_pct=('retorno_cuenta_pct','max'),peor_drawdown_pct=('drawdown_cierres_pct','max'))
               .sort_values('peor_desempate_pct',ascending=False))
    st.dataframe(summary.round(3),use_container_width=True)
    result = result.assign(comision_bps=fee,deslizamiento_bps=slip,patron=rank.pattern,tf=rank.tf,
                           direccion=rank.direction,cohorte=rank.profile,corrida=rank.run,
                           muestra=key,excluidas=len(excluded))
    st.download_button('Descargar todos los escenarios',result.to_csv(index=False).encode('utf-8-sig'),
                       'matriz_ejecucion.csv')
    st.write('Seleccioná un escenario para auditar sus operaciones.')
    table = result[DIMS+METRICS].reset_index(drop=True)
    selection_key = 'v164_'+key+repr(settings)
    idx = selected_position(st,table.round(3),selection_key,'Escenario',
                            lambda i:' · '.join(str(table.iloc[i][k]) for k in DIMS))
    if idx is None:
        return None
    row = table.iloc[idx]
    paths = replay_paths(parent['dataset'],parent['source_hashes'],data,max(hs),0.25,end,hs)
    window = at_horizon(paths,int(row.exit_min))
    levels = paths.levels.tolist()
    trades = execute(window,levels.index(row.tp_pct),levels.index(-row.sl_pct),fee,slip,detail=True)
    order = entry_orders(trades,[row.desempate])[row.desempate]
    _,ledger = Executions(trades).account(order,int(row.posiciones),bool(row.unica_por_simbolo),detail=True)
    detail = trades.join(ledger).iloc[order].reset_index(drop=True)
    detail['entrada_UTC'] = pd.to_datetime(detail.entry_ms,unit='ms',utc=True)
    detail['minuto_salida_UTC'] = pd.to_datetime(detail.exit_bar_open_ms,unit='ms',utc=True)
    exported = detail.assign(**{k:row[k] for k in DIMS},comision_bps=fee,deslizamiento_bps=slip)
    st.download_button('Descargar ejecutadas y omitidas',exported.to_csv(index=False).encode('utf-8-sig'),
                       'detalle_ejecucion.csv')
    from dashboard.views.quant_features_pre_v165_view import render_pre
    render_pre(detail.assign(en_cuenta_secuencial=detail.decision.eq('Ejecutada')), cases,
               selection_key+str(idx)+'_pre', dict(patron_base=rank.pattern, cohorte=rank.profile,
               marco_min=int(rank.tf), **{k:row[k] for k in DIMS}, comision_bps=fee, deslizamiento_bps=slip))
    see = st.selectbox('Operaciones para abrir',['Ejecutadas','Omitidas','Todas'])
    if see!='Todas':
        detail = detail[detail.decision.eq('Ejecutada') == (see=='Ejecutadas')]
    if detail.empty:
        st.info('Sin operaciones en esta selección.')
        return None
    fields=['symbol','entrada_UTC','minuto_salida_UTC','decision','cupo','capital_asignado',
            'resultado','neto_pct','aporte_neto','pair_id']
    pos = selected_position(st,detail[fields],selection_key+str(idx)+see,'Operación',
                            lambda i:f"{detail.iloc[i].symbol} · {detail.iloc[i].entrada_UTC}")
    if pos is None:
        return None
    trade = detail.iloc[pos].copy()
    sign = 1 if trade.direction=='LONG' else -1
    trade['target'] = trade.entry_price*(1+sign*row.tp_pct/100)
    trade['stop'] = trade.entry_price*(1+sign*row.sl_pct/100)
    trade['exit_min'] = int(row.exit_min)
    return trade
