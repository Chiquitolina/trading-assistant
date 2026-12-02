"""Read-only inspector for the existing Extreme Short V1 audit; no replay/trading."""
from pathlib import Path
import hashlib
import json
import math
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data.rsi_market_history_v351 import load_symbol, FIELDS, SOURCE, STEP

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / 'reports/rsi_market_v351/nov30_30d'
RUNS = ROOT / 'reports/rsi_extreme_short_v1'
KEY = ['symbol', 'signal_i', 'episode_ms']


def read_run(path, dataset):
    path, dataset = Path(path), Path(dataset)
    summary = json.loads((path/'summary.json').read_text())
    plan = json.loads((dataset/'plan.json').read_text())
    if summary['version'] != 'EXTREME_SHORT_V1' or summary['mode'] != 'EXPLORATORY_OHLC_NOT_REAL_FILLS':
        raise ValueError('Versión de resultados incompatible')
    if plan['source'] != SOURCE or tuple(plan['fields']) != FIELDS or plan['period'] != 6 or (dataset/'.fetch.lock').exists():
        raise ValueError('Dataset incompatible o en construcción')
    symbols = sorted(summary['coverage'])
    if not symbols or not set(symbols) <= set(plan['symbols']) or len(symbols) != summary['symbols']:
        raise ValueError('Universo incompatible')
    if any(summary[k] != plan[k] for k in ('start_ms','end_ms')):
        raise ValueError('Ventana histórica incompatible')
    hashes = {}
    for s in symbols:
        meta = json.loads((dataset/(s+'.json')).read_text())
        if meta['symbol'] != s or meta['status'] != summary['coverage'][s]:
            raise ValueError('Metadatos incompatibles: '+s)
        hashes[s] = meta['sha256']
    digest = hashlib.sha256(json.dumps([plan,hashes],sort_keys=True).encode()).hexdigest()
    if digest != summary['dataset_sha256']:
        raise ValueError('El histórico no coincide con el utilizado por el backtest')
    signals = pd.read_csv(path/'signals.csv')
    if not signals.empty:
        required = set(KEY+['kind','close_ms','price','rsi'])
        if not required <= set(signals.columns) or signals.duplicated(KEY+['kind']).any():
            raise ValueError('Identidad de señal inválida')
        if not set(signals.symbol) <= set(symbols):
            raise ValueError('Símbolos no registrados')
        if not (signals.close_ms == plan['origin_ms']+(signals.signal_i+1)*STEP).all():
            raise ValueError('Timestamp de señal incompatible')
        if not ((signals.close_ms > plan['start_ms']) & (signals.close_ms <= plan['end_ms'])).all():
            raise ValueError('Señal fuera de ventana')
    if len(signals) != sum(summary['signals'].values()):
        raise ValueError('Número de señales incompatible')
    return summary,plan,signals


def join_policy(path, signals, summary, policy):
    name=policy['name']; path=Path(path)
    expected=signals[signals.kind==policy['trigger']].copy() if len(signals) else signals.copy()
    all_rows=pd.read_csv(path/(name+'_all.csv'))
    selected=pd.read_csv(path/(name+'_one_slot.csv'))
    counts=summary['results'][name]
    if len(all_rows)!=counts['opportunities'] or len(selected)!=counts['selected'] or len(expected)!=len(all_rows):
        raise ValueError('Conteos de variante incompatibles')
    if all_rows.empty: return expected
    for f in (all_rows, selected):
        if len(f) and (not set(KEY+['status','end_i','limit'])<=set(f.columns) or f.duplicated(KEY).any()):
            raise ValueError('Identidad de operación inválida')
    result=expected.merge(all_rows,on=KEY,validate='one_to_one',how='inner')
    if len(result)!=len(all_rows): raise ValueError('Operaciones sin señal correspondiente')
    if len(selected):
        check=selected.merge(all_rows,on=KEY,how='inner',validate='one_to_one',suffixes=('_selected','_all'))
        if len(check)!=len(selected) or not (check.status_selected==check.status_all).all():
            raise ValueError('Slot no coincide con simulación independiente')
        result=result.merge(selected[KEY].assign(slot='SELECTED'),on=KEY,how='left',validate='one_to_one')
    else: result['slot']=None
    # Reproduce the historical runner's sort and stop on first censored selection.
    result=result.sort_values(['signal_i','symbol']).reset_index(drop=True)
    censored=False; busy=-1; labels=[]
    for row in result.itertuples():
        if censored: label='AFTER_CENSOR'
        elif row.signal_i<=busy: label='SLOT_BLOCKED'
        else:
            label='SELECTED'; busy=row.end_i; censored=str(row.status).startswith('CENSORED')
        labels.append(label)
    if not np.array_equal(result.slot.fillna('').eq('SELECTED').to_numpy(),np.array(labels)=='SELECTED'):
        raise ValueError('Selección de slot no reproducible')
    result['slot']=labels
    if labels.count('SLOT_BLOCKED')!=counts['slot_skipped'] or labels.count('AFTER_CENSOR')!=counts['unprocessed_after_censor']:
        raise ValueError('Conteos de slot incompatibles')
    # Never copy future formation labels onto EXTREME signals.
    if 'family' not in result: result['family']=None
    return result


def checked_grid(dataset,plan,event):
    symbol=str(event['symbol'])
    if symbol not in plan['symbols']: raise ValueError('Símbolo fuera del plan')
    grid,meta=load_symbol(Path(dataset),plan,symbol)
    i=int(event['signal_i'])
    if not 0<=i<len(grid) or int(event['close_ms'])!=plan['origin_ms']+(i+1)*STEP:
        raise ValueError('Índice incompatible')
    if not math.isclose(float(grid[i,3]),float(event['price']),rel_tol=1e-10) or not math.isclose(float(grid[i,6]),float(event['rsi']),abs_tol=1e-8):
        raise ValueError('Precio/RSI no coincide con la señal archivada')
    return grid


def make_chart(grid,plan,event,signals,policy,rules,pre=60,post=15,reveal=False,zoom=False):
    i=int(event['signal_i']); origin=int(plan['origin_ms'])
    a=max(0,i-pre); b=min(len(grid),i+1+(post if reveal else 0))
    indexes=np.arange(a,b); times=pd.to_datetime(origin+(indexes+1)*STEP,unit='ms',utc=True)
    g=grid[a:b]; fig=make_subplots(rows=3,cols=1,shared_xaxes=True,row_heights=[.58,.15,.27],vertical_spacing=.035)
    fig.add_trace(go.Candlestick(x=times,open=g[:,0],high=g[:,1],low=g[:,2],close=g[:,3],name='Precio'),row=1,col=1)
    fig.add_trace(go.Bar(x=times,y=g[:,4],marker_color=np.where(g[:,3]>=g[:,0],'#16a878','#dc5555'),name='Volumen'),row=2,col=1)
    fig.add_trace(go.Scatter(x=times,y=g[:,6],mode='lines',line=dict(color='#a78bfa'),name='RSI6',connectgaps=False),row=3,col=1)
    for level in (50,rules['floor'],rules['extreme']):
        fig.add_hline(y=level,line_dash='dot',line_color='#9ca3af',row=3,col=1,annotation_text=f'{level:g}')
    def time_at(j): return pd.to_datetime(origin+(int(j)+1)*STEP,unit='ms',utc=True)
    def marker(j,label,color):
        if a<=j<b:
            fig.add_vline(x=time_at(j).to_pydatetime(),line_dash='dash',line_color=color,opacity=.8)
            fig.add_annotation(x=time_at(j),y=1,yref='paper',text=label,showarrow=False,font=dict(color=color),xanchor='left')
    episode=signals[(signals.symbol==event['symbol']) & (signals.episode_ms==event['episode_ms'])]
    for e in episode.itertuples():
        if not reveal and e.signal_i>i: continue
        if a<=e.signal_i<b:
            color={'EXTREME':'#f59e0b','FORMATION':'#38bdf8','REJECTION':'#f472b6'}[e.kind]
            fig.add_trace(go.Scatter(x=[time_at(e.signal_i)],y=[e.rsi],mode='markers+text',text=[e.kind],textposition='bottom center',marker=dict(size=9,color=color),name=e.kind),row=3,col=1)
    marker(i,'SEÑAL','#f59e0b')
    if reveal:
        limit=float(event['limit']); tp=limit*(1-policy['tp_pct']/100); sl=limit*(1+policy['sl_pct']/100)
        start=i+1+int(policy['delay']); ttl_end=start+int(policy['ttl'])-1
        # Draw levels only over the relevant scenario, never PRE.
        stop=int(event['end_i']); right=min(b-1,stop)
        for level,label,color in ((limit,'LIMIT','#38bdf8'),(tp,'TP','#16a878'),(sl,'SL','#dc5555')):
            if start<=right:
                fig.add_trace(go.Scatter(x=[time_at(start),time_at(right)],y=[level,level],mode='lines',line=dict(color=color,dash='dot'),name=label),row=1,col=1)
        if start<b: marker(start,'1ª VELA ACTIVA','#38bdf8')
        if pd.notna(event.get('fill_i')): marker(int(event['fill_i']),'FILL SIM.','#38bdf8')
        marker(stop,str(event['status']),'#dc5555' if str(event['status']).startswith('SL') else '#16a878' if event['status']=='TP' else '#9ca3af')
        if pd.notna(event.get('exit_price')) and a<=stop<b:
            fig.add_trace(go.Scatter(x=[time_at(stop)],y=[event['exit_price']],mode='markers',marker=dict(size=10,symbol='x',color='#f472b6'),name='Salida simulada'),row=1,col=1)
        if i+1<b: fig.add_vrect(x0=time_at(i),x1=time_at(b-1),fillcolor='#16a878',opacity=.06,line_width=0)
    fig.update_yaxes(title_text='Precio',row=1,col=1)
    fig.update_yaxes(title_text='Vol.',row=2,col=1)
    fig.update_yaxes(title_text='RSI6',range=[90,100.5] if zoom else [0,105],row=3,col=1)
    fig.update_xaxes(rangeslider_visible=False)
    fig.update_layout(template='plotly_dark',height=720,margin=dict(l=12,r=15,t=38,b=15),legend=dict(orientation='h',y=-.06),hovermode='x unified')
    return fig


def render_extreme_short():
    import streamlit as st
    st.subheader('RSI Extreme Short Lab · V1 Visual')
    st.caption('Histórico 1m · solo lectura · precios y RSI archivados. Las ejecuciones son escenarios OHLC V1, no fills reales.')
    runs=[p for p in sorted(RUNS.glob('*')) if p.is_dir() and (p/'summary.json').is_file()]
    if not runs: st.info('No hay resultados. Ejecutá el auditor Extreme Short V1.'); return
    path=st.selectbox('Investigación',runs,format_func=lambda p:p.name,key='extshort_run')
    try:
        summary,plan,signals=read_run(path,DATASET)
        rules=summary['rules']; st.caption(f"RSI extremo ≥ {rules['extreme']:g} · piso ≥ {rules['floor']:g} · {summary['symbols']} símbolos")
        st.dataframe(pd.DataFrame([dict(variante=k,operaciones=v['resolved'],ordenes=v['selected'],bloqueadas=v['slot_skipped'],neto_medio_pct=v['mean_net_pct'],PF=v['profit_factor']) for k,v in summary['results'].items()]),hide_index=True,use_container_width=True)
        if signals.empty: st.info('Sin señales.'); return
        policy_name=st.selectbox('Variante',list(summary['results']),key='extshort_policy')
        policy=next(p for p in summary['policies'] if p['name']==policy_name)
        df=join_policy(path,signals,summary,policy)
        if df.empty: st.info('Sin señales para esta variante.'); return
        reveal=st.checkbox('Mostrar POST y resultados simulados',value=False,key='extshort_reveal')
        a,b,c=st.columns(3)
        sym=a.selectbox('Símbolo',['Todos']+sorted(df.symbol.unique()),key='extshort_symbol')
        fam=b.selectbox('Familia',['Todas']+sorted(df.family.dropna().unique()),key='extshort_family')
        scope=c.selectbox('Slot',['Todos','SELECTED','SLOT_BLOCKED','AFTER_CENSOR'] if reveal else ['Todos'],key='extshort_scope')
        if sym!='Todos': df=df[df.symbol==sym]
        if fam!='Todas': df=df[df.family==fam]
        if scope!='Todos': df=df[df.slot==scope]
        if reveal:
            state=st.selectbox('Resultado OHLC',['Todos']+sorted(df.status.unique()),key='extshort_status')
            if state!='Todos': df=df[df.status==state]
        if df.empty: st.info('No hay casos para estos filtros.'); return
        df=df.sort_values(['signal_i','symbol']).reset_index(drop=True)
        st.caption(f'{len(df)} casos en la selección. El modo PRE oculta POST, estado y selección de slot; el resumen global sigue visible.')
        def label(j):
            r=df.iloc[j]; t=pd.to_datetime(r.close_ms,unit='ms',utc=True)
            return f'{r.symbol} · {t:%d/%m %H:%M UTC} · RSI {r.rsi:.2f}'+(f' · {r.status} · {r.slot}' if reveal else '')
        j=st.selectbox('Inspeccionar caso',range(len(df)),format_func=label,key='extshort_case')
        event=df.iloc[j].to_dict(); pre=st.slider('Velas PRE',20,180,60,key='extshort_pre'); post=st.slider('Velas POST',5,60,15,key='extshort_post') if reveal else 0
        zoom=st.checkbox('Zoom RSI 90–100 (recorta valores inferiores)',value=False,key='extshort_zoom')
        grid=checked_grid(DATASET,plan,event)
        st.plotly_chart(make_chart(grid,plan,event,signals,policy,rules,pre,post,reveal,zoom),use_container_width=True,key='extshort_chart')
        columns=['symbol','kind','close_ms','rsi','price','family','anchor_high','anchor_rsi','pump_pct','extension_pct','age_bars']
        if reveal: columns+=['status','slot','limit','fill_i','end_i','exit_price','net_pct']
        st.dataframe(pd.DataFrame([event]).reindex(columns=columns),hide_index=True,use_container_width=True)
        if reveal:
            st.caption('La hora de fill/salida representa el cierre de la vela de simulación, no un timestamp intravela. V1 omite una vela y no concede TP en la vela de fill; SL sí. SLOT_BLOCKED es un escenario contrafactual no operado.')
        st.download_button('Descargar selección CSV',df.reindex(columns=columns).to_csv(index=False).encode('utf-8'),'extreme_short_cases.csv','text/csv',key='extshort_download')
    except (OSError,ValueError,KeyError,TypeError,IndexError) as exc:
        st.error(f'No se puede inspeccionar el resultado: {exc}')
