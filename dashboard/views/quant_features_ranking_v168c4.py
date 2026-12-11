"""C4: independent descriptive and execution rankings; no new PRE selection."""
from hashlib import sha256
import numpy as np
import pandas as pd
from dashboard.views.quant_features_confluence_auto_v161 import KEY, CONTEXT, compare_matrix

PERIODS = ('dev','check')
BASE_METRICS = ['mean_pct','median_pct','mfe_median_pct','mae_median_pct','positive_pct','days','equal_asset_mean_pct']
QUALITY = {'Tasa GOOD (%)':'good','MFE mediano (%)':'mfe_median_pct','Menor MAE mediano (%)':'mae_median_pct',
           'Relación de medianas MFE/MAE':'excursion_ratio','Retornos brutos positivos (%)':'positive_pct'}
ECON = {'Retorno neto medio (%)':'net_mean','Retorno neto mediano (%)':'net_median',
        'Retorno bruto medio (%)':'mean_pct','Retorno bruto mediano (%)':'median_pct',
        'Retorno medio con igual peso por activo (%)':'equal_asset_mean_pct'}
DETAIL = {'Profit Factor neto':'pf_net','Win rate neto (%)':'net_win','MFE medio (%)':'mfe_mean','Menor MAE medio (%)':'mae_mean',
          'Retorno neto medio por instante (%)':'event_mean'}
ACCOUNT = {'Rentabilidad neta de cuenta (%)':'account_return','Menor drawdown al cierre (%)':'account_dd',
           'Retorno / drawdown al cierre':'account_ratio','Win rate ejecutado (%)':'account_win'}
LOWER = {'mae_median_pct','mae_mean','account_dd'}


def net_return(gross, side, fee, slip):
    """Same notional cost model as V163; horizon close, no barriers/funding."""
    if not np.isfinite([fee,slip]).all() or min(fee,slip)<0 or fee+slip>=10000:
        raise ValueError('Costes inválidos')
    if isinstance(side,str):
        if side not in ('LONG','SHORT'): raise ValueError('Dirección inválida')
        sign=1 if side=='LONG' else -1
    else:
        if not pd.Series(side).isin(['LONG','SHORT']).all(): raise ValueError('Dirección inválida')
        sign=np.where(np.asarray(side)=='LONG',1,-1)
    return gross-(fee+slip)*(2+sign*gross/100)/100


def safe_ratio(a,b):
    # Zero denominator is intentionally unknown, not an arbitrary best score.
    return a / b.where(b.gt(0))


def build_ranking(matrix, fee=4., slip=1., bucket='YES'):
    if bucket not in ('YES','NO'): raise ValueError('Grupo inválido')
    ranking=compare_matrix(matrix)
    if ranking.empty:return ranking
    source=matrix.loc[matrix.pattern.ne('BASELINE') & matrix.bucket.eq(bucket),KEY+['split',*BASE_METRICS]]
    if source.duplicated(KEY+['split']).any():raise ValueError('Matriz duplicada')
    wide=source.set_index(KEY+['split']).unstack('split')
    flat=pd.DataFrame(index=wide.index)
    for period in PERIODS:
        for k in BASE_METRICS:
            flat[f'{k}_{period}']=wide.get((k,period),pd.Series(np.nan,index=wide.index))
    r=ranking.merge(flat.reset_index(),on=KEY,how='left',validate='one_to_one')
    for p in PERIODS:
        r[f'n_{p}']=r[f'n_{p}_{bucket}']
        r[f'assets_{p}']=r[f'activos_{p}_{bucket}']
        r[f'good_{p}']=r[f'buenos_pct_{p}_{bucket}']
        r[f'net_mean_{p}']=net_return(r[f'mean_pct_{p}'],r.direction,fee,slip)
        r[f'net_median_{p}']=net_return(r[f'median_pct_{p}'],r.direction,fee,slip)
        r[f'excursion_ratio_{p}']=safe_ratio(r[f'mfe_median_pct_{p}'],r[f'mae_median_pct_{p}'])
    return r.assign(grupo=bucket,comision_bps=fee,deslizamiento_bps=slip)


def sorted_ranking(r, metric, period='both', min_cases=50,min_assets=10,min_days=1,min_net=None,positive_both=False):
    """When both, require both observations; score by weaker period, not pooled."""
    periods=PERIODS if period=='both' else (period,)
    z=r.copy();mask=pd.Series(True,index=z.index)
    for p in periods:
        mask &= z[f'n_{p}'].ge(min_cases)&z[f'assets_{p}'].ge(min_assets)&z[f'days_{p}'].ge(min_days)
        mask &= np.isfinite(z[f'{metric}_{p}'])
        if min_net is not None:mask &= z[f'net_mean_{p}'].ge(min_net)
    if positive_both:
        field='account_return' if metric.startswith('account_') else 'net_mean'
        mask &= z[f'{field}_dev'].gt(0)&z[f'{field}_check'].gt(0)
    z=z[mask].copy(); lower=metric in LOWER
    values=z[[f'{metric}_{p}' for p in periods]]
    z['score']=values.max(axis=1,skipna=False) if lower else values.min(axis=1,skipna=False)
    return z.sort_values(['score',*KEY],ascending=[lower]+[True]*len(KEY),ignore_index=True)


def case_metrics(cases,h,fee,slip):
    valid=cases[cases.outcome.ne('CENSORED')]
    gross=valid[f'return_{h}'].astype(float);net=net_return(gross,valid.direction,fee,slip)
    gains=net[net.gt(0)].sum();loss=-net[net.lt(0)].sum()
    return dict(pf_net=gains/loss if loss>0 else np.nan,net_win=100*net.gt(0).mean() if len(net) else np.nan,
                mfe_mean=valid[f'mfe_{h}'].mean(),mae_mean=valid[f'mae_{h}'].mean(),
                event_mean=net.groupby(valid.entry_ms).mean().mean(),events=valid.entry_ms.nunique())


def account_metrics(trades,slots,order,unique_symbol):
    from engine.live.data.quant_features_execution_v164 import Executions,entry_orders
    if trades.empty:return dict(account_return=np.nan,account_dd=np.nan,account_ratio=np.nan,account_win=np.nan,account_trades=0,account_replayed=0)
    m,_=Executions(trades).account(entry_orders(trades,[order])[order],slots,unique_symbol,detail=True)
    dd=m['drawdown_cierres_pct']
    return dict(account_return=m['retorno_cuenta_pct'],account_dd=dd,
                account_ratio=m['retorno_cuenta_pct']/dd if dd>0 else np.nan,account_win=m['positivos_pct'],
                account_trades=m['operaciones'],account_replayed=len(trades))


def detailed_ranking(r,catalog,manifest,parent,classify,fee,slip,replay=None,settings=None):
    """Single context only. Reconcile each pattern with matrix. Replay union once."""
    from dashboard.views.quant_features_cases_v162 import cases_for_row
    if r.empty:return r
    if len(r[CONTEXT].drop_duplicates())!=1:raise ValueError('Elegí un contexto único')
    h=int(r.iloc[0].horizon_min);bucket=r.iloc[0].grupo
    if r.grupo.nunique()!=1:raise ValueError('Grupo no único')
    population={}
    for i,row in r.iterrows():
        population[i]=cases_for_row(catalog,row,manifest,parent,PERIODS,bucket,classify)
    trades=None
    if settings is not None:
        from engine.live.data.quant_features_tp_sl_v163 import ID,execute
        tp,sl,slots,order,unique_symbol=settings
        union=pd.concat([c.loc[c.outcome.ne('CENSORED'),ID] for c in population.values()],ignore_index=True).drop_duplicates()
        end=dict(dev=min(manifest['end_ms'],parent['development_end_ms']),check=min(manifest['end_ms'],parent['end_ms']))
        paths=replay(parent['dataset'],parent['source_hashes'],union,h,.25,end)
        levels=paths.levels.tolist()
        trades=execute(paths,levels.index(tp),levels.index(sl),fee,slip,detail=True)
    records=[]
    for i,c in population.items():
        row=r.loc[i];out={k:row[k] for k in KEY}
        for p in PERIODS:
            subset=c[c.periodo.eq(p)];metrics=case_metrics(subset,h,fee,slip)
            if trades is not None:
                ids=subset[ID].drop_duplicates()
                t=trades.merge(ids,on=ID,how='inner',validate='one_to_one').reset_index(drop=True)
                metrics.update(account_metrics(t,slots,order,unique_symbol))
                metrics['account_excluded']=int(subset.outcome.ne('CENSORED').sum())-len(t)
            out.update({f'{k}_{p}':v for k,v in metrics.items()})
        records.append(out)
    result=r.merge(pd.DataFrame(records),on=KEY,validate='one_to_one')
    if settings is not None:
        result=result.assign(account_tp_pct=tp,account_sl_pct=-sl,account_slots=slots,account_order=order,account_unique_symbol=unique_symbol)
    return result


def render(matrix,scope,load_context=None,manifest=None,classify=None,replay=None,source_root=None):
    import streamlit as st
    from dashboard.views.quant_features_confluence_auto_v161 import render as original
    from dashboard.views.quant_features_cases_v162 import selected_position
    st.subheader('Research Ranking · V1.6.8-C.4')
    mode=st.radio('Tipo de investigación',['Contribución del patrón (original)','Calidad absoluta','Rentabilidad individual','Métricas individuales avanzadas','Rentabilidad de cuenta','Optimización automática de cartera','Auditoría de oportunidades y horizontales','Detector de estructura y contexto'],horizontal=True)
    if mode=='Detector de estructura y contexto':
        from dashboard.views.quant_features_structure_v168c62_view import render as render_c62
        if source_root is None:st.error('Falta ruta de la fuente');return None
        render_c62(source_root);return None
    if mode=='Auditoría de oportunidades y horizontales':
        from dashboard.views.quant_features_opportunity_v168c61_view import render as render_c61
        if source_root is None:st.error('Falta ruta de la fuente');return None
        render_c61(source_root);return None
    if mode=='Optimización automática de cartera':
        from dashboard.views.quant_features_portfolio_v168c5_view import render as render_c5
        if source_root is None:st.error('Falta ruta de la fuente');return None
        render_c5(source_root);return None
    if mode.startswith('Contribución'):return original(matrix,scope)
    st.caption('Rankings retrospectivos. DEV y CHECK se mantienen separados; ambos son noviembre ya explorado. Los patrones, cohortes y horizontes se solapan. No constituye validación independiente.')
    c=st.columns(3)
    fee=c[0].number_input('Comisión por lado (bps)',0.,100.,4.,.5,key='c4_fee')
    slip=c[1].number_input('Deslizamiento por lado (bps)',0.,100.,1.,.5,key='c4_slip')
    bucket=c[2].selectbox('Grupo a ordenar',['YES','NO'],format_func=lambda v:'Con patrón' if v=='YES' else 'Sin patrón',key='c4_bucket')
    try:r=build_ranking(matrix,fee,slip,bucket)
    except (KeyError,ValueError) as exc:st.error(f'Matriz incompatible: {exc}');return None
    if r.empty:st.info('Sin patrones');return None
    detailed=mode in ('Métricas individuales avanzadas','Rentabilidad de cuenta')
    account=mode=='Rentabilidad de cuenta'
    if detailed:
        contexts=r[CONTEXT].drop_duplicates().sort_values(CONTEXT)
        opts=list(contexts.itertuples(index=False,name=None))
        ctx=st.selectbox('Contexto de cálculo (corrida · TF · dirección · cohorte · POST)',opts,format_func=lambda x:' · '.join(map(str,x)))
        for k,v in zip(CONTEXT,ctx):r=r[r[k].eq(v)]
    else:
        c=st.columns(5)
        for i,k in enumerate(CONTEXT):
            v=c[i].selectbox({'run':'Corrida','tf':'TF (min)','direction':'Dirección','profile':'Cohorte','horizon_min':'POST (min)'}[k],['Todos',*sorted(r[k].unique())],key='c4_filter_'+k)
            if v!='Todos':r=r[r[k].eq(v)]
    options=ACCOUNT if account else DETAIL if detailed else QUALITY if mode=='Calidad absoluta' else ECON
    c=st.columns(2)
    metric=options[c[0].selectbox('Ordenar por',list(options),key='c4_metric_'+mode)]
    period=c[1].selectbox('Período del ranking',['both','dev','check'],format_func=lambda x:{'both':'Ambos: peor de los dos','dev':'DEV','check':'CHECK'}[x],key='c4_period')
    c=st.columns(4)
    min_cases=c[0].number_input('Mínimo casos por período',1,100000,50,key='c4_n')
    min_assets=c[1].number_input('Mínimo activos por período',1,1000,10,key='c4_assets')
    min_days=c[2].number_input('Mínimo días por período',1,365,1,key='c4_days')
    use_min=c[3].checkbox('Exigir expectativa neta mínima',False,key='c4_use_min')
    min_net=st.number_input('Retorno neto medio mínimo (%)',-100.,100.,0.,.05,key='c4_min') if use_min else None
    positive=st.checkbox('Positivo en DEV y CHECK',False,key='c4_positive_'+mode)
    settings=None
    if account:
        from engine.live.data.quant_features_execution_v164 import ORDERS
        c=st.columns(5);levels=[i/4 for i in range(1,21)]
        tp=c[0].selectbox('TP (%)',levels,index=15);sl=c[1].selectbox('SL (%)',levels,index=7)
        slots=c[2].selectbox('Slots',list(range(1,11)));order=c[3].selectbox('Desempate',list(ORDERS),index=2)
        unique=c[4].checkbox('Una posición por símbolo',True)
        settings=(tp,sl,slots,order,unique)
        st.caption('Cada patrón se simula por separado, con el POST seleccionado como Time Exit, TP/SL por primer toque y capital dividido entre slots. Cuentas reiniciadas por período. DD al cierre, sin funding ni apalancamiento. No es una matriz de optimización global.')
    elif detailed:st.caption('Se calculan sobre todas las señales evaluables del contexto, sin límites de capital. Profit Factor sin pérdidas y ratios con denominador cero quedan sin dato.')
    else:st.caption('Datos de la matriz congelada. Retorno neto estimado al cierre del POST, sin TP/SL ni límites de capital; costes sobre entrada y salida. MFE y MAE son medianas, no retornos de cuenta.')
    if detailed:
        if load_context is None:st.error('Falta acceso al catálogo');return None
        cache_key=sha256(repr((scope,ctx,bucket,fee,slip,settings)).encode()).hexdigest()
        if st.button('Calcular ranking del contexto',key='c4_calc'):
            try:
                with st.spinner('Cargando catálogo y reconciliando patrones…'):
                    catalog,parent=load_context(ctx[0],int(ctx[-1]))
                    result=detailed_ranking(r,catalog,manifest,parent,classify,fee,slip,replay,settings)
                st.session_state['c4_last']=(cache_key,result)
            except (KeyError,ValueError,OSError) as exc:st.error(str(exc));return None
        previous=st.session_state.get('c4_last')
        if previous is None or previous[0]!=cache_key:st.info('Calculá el ranking para estos parámetros.');return None
        r=previous[1]
    z=sorted_ranking(r,metric,period,min_cases,min_assets,min_days,min_net,positive)
    if account:
        min_ops=st.number_input('Mínimo operaciones ejecutadas por período',1,100000,10,key='c4_min_ops')
        for p in PERIODS if period=='both' else (period,):z=z[z[f'account_trades_{p}'].ge(min_ops)]
        z=z.reset_index(drop=True)
    z=z.assign(criterio=metric,periodo_ranking=period)
    st.write(f'{len(z):,} comparaciones cumplen los filtros de {len(r):,}.')
    if z.empty:st.info('Sin resultados elegibles; revisá filtros y cobertura.');return None
    cols=[*KEY,'score',f'{metric}_dev',f'{metric}_check','net_mean_dev','net_mean_check','good_dev','good_check','n_dev','n_check','assets_dev','assets_check','days_dev','days_check']
    if detailed:cols+=['events_dev','events_check']
    if account:cols+=['account_trades_dev','account_trades_check','account_excluded_dev','account_excluded_check','account_dd_dev','account_dd_check','account_return_dev','account_return_check']
    cols=list(dict.fromkeys(cols)); table=z[cols].round(4)
    labels=dict(zip(KEY,['Corrida','TF (min)','Dirección','Cohorte','POST (min)','Patrón']))
    labels['score']='Score (criterio elegido)'
    metric_labels={v:k for opts in (QUALITY,ECON,DETAIL,ACCOUNT) for k,v in opts.items()}
    metric_labels.update(n='Señales evaluables',assets='Activos',days='Días',good='GOOD (%)',events='Instantes de entrada',account_trades='Operaciones ejecutadas',account_excluded='Excluidas replay')
    for field in cols:
        for p in PERIODS:
            if field.endswith('_'+p):labels[field]=metric_labels.get(field[:-len(p)-1],field[:-len(p)-1])+' · '+p.upper()
    table=table.rename(columns=labels)
    selection=sha256((scope+mode+repr((metric,period,bucket,fee,slip,settings))+z[KEY].to_csv(index=False)).encode()).hexdigest()[:24]
    st.download_button('Descargar ranking filtrado (CSV)',z.to_csv(index=False).encode('utf-8-sig'),'uq_c4_ranking.csv',key='c4_export')
    pos=selected_position(st,table,'c4_rank_'+selection,'Comparación para abrir',lambda i:' · '.join(str(z.iloc[i][k]) for k in KEY))
    return None if pos is None else z.iloc[pos]
