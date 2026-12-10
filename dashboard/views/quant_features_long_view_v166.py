from pathlib import Path
import pandas as pd
import streamlit as st
from dashboard.views.quant_features_cases_v162 import selected_position
from dashboard.views.quant_features_tp_sl_v163_view import replay_paths
from engine.live.data.quant_features_geometry_audit_v12 import sha
from engine.live.data.quant_features_tp_sl_v163 import execute, ID
from engine.live.data.quant_features_execution_v164 import Executions, entry_orders, ORDERS

KEY = ['symbol','pair_id','entry_ms','close_ms']
ATTR = ['rsi_h1','rsi_h2','delta_rsi','flow_status']


@st.cache_data(max_entries=2,show_spinner='Buscando las señales de la estrategia…')
def load_candidates(root, entries):
    parts = []
    cols = [*KEY,*ATTR,'direction','tf','cohort_M1>=10','p_exhaustion_24']
    for rel,digest in entries:
        path = Path(root)/rel
        if sha(path)!=digest:
            raise ValueError('Archivo alterado: '+rel)
        z = pd.read_csv(path,usecols=cols)
        keep = (z.tf.eq(3) & z.direction.eq('LONG') & z['cohort_M1>=10'].eq(True)
                & z.p_exhaustion_24.eq(1) & z.rsi_h1.gt(10) & z.rsi_h1.le(15)
                & z.delta_rsi.between(3,10))
        parts.append(z.loc[keep,KEY+ATTR+['direction']])
    return pd.concat(parts,ignore_index=True)


def strategy_view(root,m,parent,run):
    st.subheader('LONG 3m · agotamiento vendedor')
    st.caption('M1 ≥ 10 ATR · agotamiento de 24 velas · primer RSI6 >10 y ≤15 · diferencia RSI de 3 a 10. '
               'TP +4 %, SL −2 %, máximo 30 minutos, un cupo y desempate fijo 42. Costes de 5 bps por lado.')
    rels=[f'cases/{run.name}/{sym}.csv.gz' for sym in m['symbols']]
    cases=load_candidates(str(root),tuple((r,m['file_hashes'][r]) for r in rels))
    if cases.empty:
        st.info('Sin señales para la estrategia en esta corrida.')
        return None
    source=st.radio('Historial',['Toda la corrida','37 operaciones de la auditoría'],horizontal=True)
    if source.startswith('37'):
        ref=pd.read_csv(Path(__file__).with_name('long_3m_auditoria_37.csv'))
        trades=ref.merge(cases,on=KEY,validate='one_to_one').rename(columns={'precio_entrada':'entry_price','precio_salida':'exit_price'})
        trades['decision']='Ejecutada'
        st.caption(f'{len(trades)} de las 37 operaciones auditadas están presentes en esta corrida.')
    else:
        cases=cases.assign(periodo='corrida')
        paths=replay_paths(parent['dataset'],parent['source_hashes'],cases[ID],30,1.,
                           {'corrida':m['end_ms']})
        if len(paths.excluded):
            with st.expander(f'{len(paths.excluded)} señales sin ventana completa'):
                st.dataframe(paths.excluded,use_container_width=True)
        if paths.cases.empty:
            st.info('Sin ventanas de 30 minutos completas.')
            return None
        trades=execute(paths,3,1,4,1,detail=True)
        order=entry_orders(trades,[ORDERS[2]])[ORDERS[2]]
        stats,book=Executions(trades).account(order,1,detail=True)
        trades=trades.join(book[['decision']]).merge(cases[KEY+ATTR],on=KEY,validate='one_to_one')
        st.write(f"{len(trades)} señales evaluables · {stats['operaciones']} ejecutadas · "
                 f"{stats['retorno_cuenta_pct']:+.2f} % acumulado en la corrida.")
    if trades.empty:
        return None
    trades=trades.sort_values(['entry_ms','symbol','pair_id']).copy()
    trades['entrada_utc']=pd.to_datetime(trades.entry_ms,unit='ms',utc=True)
    trades['dia']=trades.entrada_utc.dt.strftime('%Y-%m-%d')
    c=st.columns(3)
    group=c[0].selectbox('Ver',['Ejecutadas','Todas las señales','Omitidas'])
    day=c[1].selectbox('Día UTC',['Todos',*sorted(trades.dia.unique())])
    asset=c[2].selectbox('Activo',['Todos',*sorted(trades.symbol.unique())])
    if group!='Todas las señales':
        trades=trades[trades.decision.eq('Ejecutada')==(group=='Ejecutadas')]
    if day!='Todos': trades=trades[trades.dia.eq(day)]
    if asset!='Todos': trades=trades[trades.symbol.eq(asset)]
    if trades.empty:
        st.info('Sin operaciones para esta selección.')
        return None
    trades=trades.reset_index(drop=True)
    cols=['entrada_utc','symbol','decision','resultado','neto_pct','entry_price','exit_price',*ATTR,'pair_id']
    st.write(f'{len(trades)} filas. Marcá una para abrir sus gráficos.')
    st.download_button('Descargar listado',trades[cols].to_csv(index=False).encode('utf-8-sig'),'long_3m_operaciones.csv')
    i=selected_position(st,trades[cols],str((m['plan_sha256'],run.name,source,group,day,asset)),
                        'Operación',lambda j:f'{trades.iloc[j].symbol} · {trades.iloc[j].entrada_utc}')
    if i is None: return None
    trade=trades.iloc[i].copy()
    trade['target']=trade.entry_price*1.04
    trade['stop']=trade.entry_price*.98
    trade['exit_bar_open_ms']=trade.capital_libre_ms-60000
    return trade
