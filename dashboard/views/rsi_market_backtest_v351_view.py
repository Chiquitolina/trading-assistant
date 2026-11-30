"""Read-only offline results viewer. Run research from CLI, not Streamlit."""
import json
from pathlib import Path
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
from engine.live.data.rsi_market_history_v351 import load_symbol, STEP, file_sha

ROOT=Path('reports/rsi_market_v351')


from dashboard.views.rsi_market_backtest_v351_chart import inspector

def frame(path):
    if not path.exists() or not path.stat().st_size:return pd.DataFrame()
    return pd.read_csv(path)


def render_backtest():
    st.header('RSI Extreme Reaction Backtesting V3.5.1')
    st.caption('Offline · solo lectura · Binance USD-M OHLCV 1m · no órdenes reales')
    st.info('Los resultados se generan por CLI. No se descarga ni ejecuta una matriz desde el dashboard. El test final no se usa para ordenar candidatos.')
    runs=sorted(p.parent for p in ROOT.glob('*/run.json') if p.is_file())
    manual=st.text_input('Carpeta de resultados (opcional, si está fuera del directorio habitual)',key='v351_path')
    if manual.strip():path=Path(manual.strip())
    elif runs:path=st.selectbox('Investigación',runs,format_func=str,key='v351_run')
    else:st.warning('No hay investigaciones. Ejecutar el comando CLI del README.');return
    try:
        run=json.loads((path/'run.json').read_text(encoding='utf-8'))
        if run['phase']!='COMPLETE':st.warning('Ejecución incompleta. No se muestran resultados parciales como definitivos.');return
        for name,digest in run['output_hashes'].items():
            # Large exploration episode archive is not read by this view.
            if name=='episodes_explore.csv.gz':continue
            if file_sha(path/name)!=digest:raise ValueError(f'Hash no coincide: {name}')
        selection=json.loads((path/'selection_frozen.json').read_text(encoding='utf-8'))
    except (OSError,ValueError,KeyError) as e:st.error(str(e));return
    st.caption(f"Dataset {run['dataset_fingerprint'][:16]} · {run['profile']} · retraso extra {run['delay_bars']} vela(s)")
    st.dataframe(pd.DataFrame(run['coverage']),hide_index=True)
    st.write({k:[str(pd.to_datetime(v,unit='ms',utc=True)) for v in pair] for k,pair in run['bounds'].items()})
    matrix=frame(path/'matrix_explore.csv');react=frame(path/'reaction_explore.csv')
    st.subheader('B · Reacciones de exploración (sin costes)')
    side=st.selectbox('Dirección',['SHORT','LONG'],key='v351_side');mode=st.selectbox('Mecanismo',['DIRECT','EXIT','SUSTAINED','SECOND'],key='v351_mode')
    st.dataframe(react[(react.side==side)&(react['mode']==mode)],hide_index=True)
    st.subheader('D · Matriz individual — solo exploración')
    cost=st.selectbox('Coste total (%)',sorted(matrix.cost.unique()),index=list(sorted(matrix.cost.unique())).index(.12),key='v351_matrix_cost')
    m=matrix[(matrix.side==side)&(matrix['mode']==mode)&(matrix.cost==cost)&(matrix.resolved>=run['min_trades'])&(matrix.coverage>=.99)]
    st.dataframe(m.sort_values('mean_net',ascending=False).head(200),hide_index=True)
    st.caption('Ranking descriptivo, no cartera. Matriz completa disponible en matrix_explore.csv.')
    st.subheader('C/D · Candidatos de cartera congelados antes de validación')
    rows=[]
    for c in selection['candidates']:
        rows.append(dict(id=c['id'],configs=json.dumps(c['configs']),explore_return=c['explore']['return_pct'],validation_return=c['validation']['return_pct'],validation_trades=c['validation']['trades'],validation_dd=c['validation']['max_drawdown_pct'],validation_halt=bool(c['validation']['halt'])))
    if rows:st.dataframe(pd.DataFrame(rows).sort_values('validation_return',ascending=False),hide_index=True)
    winner=selection['winner']; choices={c['id']:f"{c['id']}_validation_trades.csv" for c in selection['candidates']}
    st.subheader('Test final · configuración congelada')
    if winner:
        st.json(winner['configs']);st.write(run['test']);st.dataframe(pd.DataFrame(json.loads((path/'test_sensitivity.json').read_text())),hide_index=True);choices={'TEST FINAL': 'test_trades.csv',**choices}
    else:st.warning('Ninguna configuración superó las condiciones de exploración y validación. No se ejecutó el test final.')
    if not choices:return
    name=st.selectbox('Operaciones a inspeccionar',list(choices),key='v351_trade_run');file=path/choices[name];tr=frame(file)
    if tr.empty:st.info('Sin operaciones cerradas.');return
    x=pd.to_datetime([int(tr.entry_open_ms.iloc[0])]+tr.exit_known_ms.astype(int).tolist(),unit='ms',utc=True);fig=go.Figure(go.Scatter(x=x,y=[float(tr.capital_before.iloc[0])]+tr.capital_after.tolist(),mode='lines+markers',name='Capital realizado'));fig.update_layout(template='plotly_dark',height=320);st.plotly_chart(fig,use_container_width=True)
    f=st.radio('Resultado',['Todas','Ganadoras','Perdedoras','Neutras'],horizontal=True,key='v351_trade_filter');shown=tr if f=='Todas' else tr[tr.net_pct>0] if f=='Ganadoras' else tr[tr.net_pct<0] if f=='Perdedoras' else tr[tr.net_pct==0]
    st.dataframe(shown,hide_index=True);st.download_button('Exportar operaciones filtradas',shown.to_csv(index=False),file_name='trades_filtered.csv',mime='text/csv')
    if shown.empty:return
    i=st.selectbox('Operación',list(shown.index),format_func=lambda i:f"{shown.at[i,'symbol']} · {shown.at[i,'side']} · {pd.to_datetime(shown.at[i,'entry_open_ms'],unit='ms',utc=True)} · {shown.at[i,'net_pct']:.3f}%",key='v351_trade_index');t=shown.loc[i].to_dict()
    location=st.text_input('Dataset OHLCV (si fue movido)',value=run['dataset'],key='v351_dataset_path');post=st.checkbox('Mostrar POST',value=False,key='v351_show_post');pre_count=st.selectbox('Velas PRE',[15,30,40,60,120],index=2,key='v351_pre_count');post_count=st.selectbox('Velas adicionales después de salida',[0,15,30,60],index=2,key='v351_post_count') if post else 0
    try:
        ds=Path(location);plan=json.loads((ds/'plan.json').read_text());
        if file_sha(ds/'plan.json')!=run['plan_sha256']:raise ValueError('Plan no coincide con investigación')
        grid,meta=load_symbol(ds,plan,t['symbol'])
        if meta['sha256']!=run['symbols_sha256'][t['symbol']]:raise ValueError('Dataset del símbolo cambió respecto del backtest')
        st.plotly_chart(inspector(grid,plan['origin_ms'],t,pre=pre_count,post=post_count,show_post=post),use_container_width=True)
    except (OSError,ValueError,KeyError) as e:st.warning(f'Inspector no disponible: {e}')
    st.caption('Entrada al open siguiente (latencia cero aproximada), TP limitado, SL con gap adverso; sin ticks, funding ni liquidación real. Los horarios de salida son velas, no timestamps de fill.')

if __name__=='__main__':render_backtest()
