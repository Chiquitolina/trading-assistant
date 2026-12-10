"""On-demand TP/SL matrix and export for the open ranking row."""
import json
from pathlib import Path

import pandas as pd
import streamlit as st

from dashboard.views.quant_features_cases_v162 import selected_position
from engine.live.data.quant_features_tp_sl_v163 import ID, execute, levels_for, prepare, sequential
from engine.live.data.rsi_market_history_v351 import load_symbol
from engine.live.data.rsi_pump_divergence_v2 import valid_ohlcv


@st.cache_data(max_entries=2, show_spinner='Leyendo las velas de 1m de las señales seleccionadas…')
def replay_paths(dataset, source_hashes, cases, h, step, period_end, close_at=()):
    folder = Path(dataset)
    plan = json.loads((folder/'plan.json').read_text())
    def load(symbol):
        grid, meta = load_symbol(folder, plan, symbol)
        if meta['sha256'] != source_hashes[symbol]:
            raise ValueError(f'El histórico actual de {symbol} difiere de la corrida.')
        return grid, plan['origin_ms'], valid_ohlcv(grid)
    return prepare(cases, h, levels_for(step), load, period_end, close_at)


def render_backtest(cases, manifest, parent, rank, key):
    st.subheader('Backtest TP/SL con velas de 1 minuto')
    st.caption('Se incluyen todas las señales del patrón, cohorte, período y grupo elegidos. '
               'Se exige el horizonte 1m completo dentro de su período. Entrada al open de entry_ms. '
               'Si no toca ningún nivel se sale al cierre del horizonte. En un salto, el stop '
               'sale al open y el TP se acredita a su límite. Si ambos se tocan dentro del mismo '
               'minuto sin que la apertura resuelva el orden, se asigna SL y se marca ambiguo.')
    if cases.empty:
        st.info('Sin señales para este grupo.')
        return None
    cols = st.columns(3)
    step = cols[0].selectbox('Paso de TP y SL (%)', [0.50, 0.25, 1.0])
    fee = cols[1].number_input('Comisión por lado (bps)', 0., 100., 4., 0.5)
    slip = cols[2].number_input('Deslizamiento por lado (bps)', 0., 100., 1., 0.5)
    st.caption('Costes editables de ejemplo. 1 punto básico (bps) = 0,01 %. '
               'Se descuentan sobre el valor de entrada y salida. Sin funding.')
    end = dict(dev=min(manifest['end_ms'],parent['development_end_ms']),
               check=min(manifest['end_ms'],parent['end_ms']))
    h = int(rank.horizon_min)
    paths = replay_paths(parent['dataset'], parent['source_hashes'], cases[ID].reset_index(drop=True),
                         h, step, end)
    st.write(f'{len(paths.cases)} señales simuladas de {len(cases)} seleccionadas.')
    if not paths.excluded.empty:
        with st.expander(f'Exclusiones ({len(paths.excluded)})'):
            st.dataframe(paths.excluded, use_container_width=True)
    if paths.cases.empty:
        return None
    levels = paths.levels.tolist()
    matrix = pd.DataFrame([execute(paths, i, j, fee, slip)
                           for i in range(len(levels)) for j in range(len(levels))])
    st.write('Retorno neto medio por señal (%) · filas TP, columnas SL')
    heat = matrix.pivot(index='TP_pct', columns='SL_pct', values='media_neta_pct')
    heat = heat.reindex(columns=[-x for x in levels])
    st.dataframe(heat.round(3), use_container_width=True)
    st.download_button('Descargar matriz TP/SL', matrix.to_csv(index=False).encode('utf-8-sig'),
                       'matriz_tp_sl.csv')
    a,b = st.columns(2)
    i = a.selectbox('TP de la celda', range(len(levels)), format_func=lambda k:f'+{levels[k]:g} %',
                    index=levels.index(1.), key='tp_level_'+str(step))
    j = b.selectbox('SL de la celda', range(len(levels)), format_func=lambda k:f'−{levels[k]:g} %',
                    index=levels.index(1.), key='sl_level_'+str(step))
    trades = execute(paths, i, j, fee, slip, detail=True)
    taken, balance = sequential(trades)
    trades['en_cuenta_secuencial'] = taken
    counts = matrix.iloc[i*len(levels)+j]
    st.write(f"TP: {int(counts.TP)} · SL: {int(counts.SL)} (ambiguos: {int(counts.ambiguos_en_SL)})"
             f" · Cierre por tiempo: {int(counts.tiempo)} · Positivos netos: {counts.positivos_pct:.1f} %")
    a,b = st.columns(2)
    a.metric('Retorno neto medio por señal', f'{counts.media_neta_pct:+.3f} %')
    b.metric('Retorno acumulado de la cuenta simulada', f'{balance:+.2f} %')
    st.caption(f'Cuenta secuencial: {int(taken.sum())} operaciones de {len(trades)} señales, '
               '100 % del capital por operación, sin apalancamiento, una posición total. '
               'Desempate por símbolo y par. El capital se libera tras cerrar la vela de salida.')
    from dashboard.views.quant_features_pre_v165_view import render_pre
    render_pre(trades, cases, 'bt_pre_'+key, dict(patron_base=rank.pattern, cohorte=rank.profile,
               marco_min=int(rank.tf), exit_min=h, tp_pct=levels[i], sl_pct=-levels[j], posiciones=1,
               desempate='Símbolo A-Z', comision_bps=fee, deslizamiento_bps=slip))
    show = trades.copy()
    for field in ('entry_ms','exit_bar_open_ms'):
        show[field] = pd.to_datetime(show[field],unit='ms',utc=True)
    show = show.rename(columns={'entry_ms':'Entrada UTC','exit_bar_open_ms':'Minuto de salida UTC',
                                'entry_price':'Precio entrada','exit_price':'Precio salida'})
    export = show.assign(tp_pct=levels[i], sl_pct=-levels[j], comision_bps=fee, deslizamiento_bps=slip)
    st.download_button('Descargar operaciones de esta celda', export.to_csv(index=False).encode('utf-8-sig'),
                       'operaciones_tp_sl.csv')
    st.write('Seleccioná una operación para ver la entrada y la salida en los cinco paneles.')
    columns = ['symbol','Entrada UTC','Minuto de salida UTC','resultado','neto_pct','bruto_pct',
               'Precio entrada','Precio salida','periodo','en_cuenta_secuencial','pair_id']
    pos = selected_position(st, show[columns].reset_index(drop=True), f'bt_{key}_{step}_{i}_{j}',
                            'Operación para graficar', lambda n:f"{show.iloc[n]['symbol']} · {show.iloc[n]['Entrada UTC']}")
    if pos is None:
        return None
    trade = trades.iloc[pos].copy()
    sign = 1 if trade.direction=='LONG' else -1
    trade['target'] = trade.entry_price * (1 + sign*levels[i]/100)
    trade['stop'] = trade.entry_price * (1 - sign*levels[j]/100)
    return trade


def overlay_trade(fig, trade):
    import plotly.graph_objects as go
    entry = pd.to_datetime(trade.entry_ms, unit='ms', utc=True)
    exit_minute = pd.to_datetime(trade.exit_bar_open_ms, unit='ms', utc=True)
    end = exit_minute + pd.Timedelta(minutes=1)
    for field, name, color in [('target','TP','#389966'),('stop','SL','#d45858')]:
        fig.add_shape(type='line', x0=entry, x1=end, y0=trade[field], y1=trade[field],
                      line=dict(color=color, dash='dot'), row=1, col=1)
    fig.add_trace(go.Scatter(x=[entry,exit_minute], y=[trade.entry_price,trade.exit_price],
                             mode='markers', marker=dict(size=11,symbol=['circle','x']),
                             text=['Entrada', 'Minuto de salida · '+trade.resultado],
                             name='Operación TP/SL', hovertemplate='%{text}<br>%{x}<br>%{y}<extra></extra>'),
                  row=1, col=1)
