"""Standalone Streamlit inspector, no production menu changes.
Run from repo root: python3 -m streamlit run dashboard/views/quant_features_v1_view.py -- --run PATH
"""
import argparse,json,sys
from pathlib import Path
import pandas as pd
import numpy as np
import streamlit as st
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from engine.live.data.quant_features_v1 import METHODS,VARIANTS,select_pairs
from dashboard.views.quant_features_v1_chart import chart
from engine.live.data.rsi_market_history_v351 import load_symbol
from engine.live.data.rsi_pump_divergence_v2 import aggregate

@st.cache_data(max_entries=8,show_spinner=False)
def read_csv(path):
    try:return pd.read_csv(path)
    except pd.errors.EmptyDataError:return pd.DataFrame()

@st.cache_data(max_entries=3,show_spinner=False)
def load_bars(dataset,symbol,tf,expected_hash):
    dataset=Path(dataset);p=json.loads((dataset/'plan.json').read_text());grid,meta=load_symbol(dataset,p,symbol)
    if meta['sha256']!=expected_hash:raise ValueError('dataset differs from run')
    return aggregate(grid,p['origin_ms'],tf)


def main():
    p=argparse.ArgumentParser();p.add_argument('--run',required=True,nargs='+');a=p.parse_args();runs=[str(Path(x).resolve()) for x in a.run]
    st.set_page_config(page_title='Universal Quant Features V1',layout='wide');st.title('Universal Quant Features V1');st.caption('Investigación offline · Crypto 24/7 · Sin fills ni operaciones')
    run=Path(st.selectbox('Corrida / dataset',runs,format_func=lambda x: Path(x).name))
    if (run/'RUNNING').exists() or not (run/'summary.json').exists():st.error('Corrida no completada');return
    s=json.loads((run/'summary.json').read_text());st.caption('Dataset '+s['dataset_sha256'][:16]+' · calibración/desarrollo/comprobación cronológicos')
    if s.get('version')=='UQ_FEATURES_HTF_V1': st.caption('HTF 1h · Base '+str(s['config']['window_min']//60)+'h · Calibración mínima '+str(s['config']['min_cal'])+' · POST en minutos; percentiles extremos exploratorios')
    mode=st.radio('Vista',['Matriz','Inspector','Referencias originales'],horizontal=True,key='mode_'+str(run))
    if mode=='Referencias originales':st.dataframe(read_csv(str(run/'legacy_full.csv')),use_container_width=True);return
    if mode=='Matriz':
        f=read_csv(str(run/'matrix.csv'))
        if f.empty:st.info('Sin resultados');return
        c=st.columns(5);kind=c[0].selectbox('Familia',sorted(f.kind.unique()));side=c[1].selectbox('Dirección',['SHORT','LONG']);tf=c[2].selectbox('TF',s['tfs']);h=c[3].selectbox('POST (min)',s['horizons']);metric=c[4].selectbox('Ranking',['dev_return_mean','dev_mfe_med','dev_balanced_05_pct','dev_mfe_atr_med','dev_balanced_1atr_pct'])
        f=f[(f.kind==kind)&(f.direction==side)&(f.tf==tf)&(f.horizon_min==h)];eligible=st.checkbox('Sólo muestra mínima desarrollo',True)
        if eligible:f=f[f.dev_rank_eligible]
        st.caption('Ranking en desarrollo. Check es diagnóstico, no selección independiente.');st.dataframe(f.sort_values(metric,ascending=False),use_container_width=True);return
    c=st.columns(4);kind=c[0].selectbox('Familia',['events','impulses','references']);symbol=c[1].selectbox('Activo',s['symbols']);side=c[2].selectbox('Dirección',['SHORT','LONG']);tf=c[3].selectbox('TF',s['tfs']);e=read_csv(str(run/kind/(symbol+'.csv.gz')))
    if e.empty:st.info('No hay eventos para este archivo');return
    e=e[(e.direction==side)&(e.tf==tf)].copy()
    if e.empty:st.info('No hay eventos');return
    if kind!='references':
        c=st.columns(3);method=c[0].selectbox('Método',list(METHODS));threshold=c[1].selectbox('Umbral',METHODS[method][1]);variant=c[2].selectbox('Variante',VARIANTS if kind=='events' else ['BASE']);e=select_pairs(e,method,threshold,variant) if kind=='events' else e[(e.method==method)&(e.threshold==threshold)]
    else:
        profile=st.selectbox('Perfil',sorted(e.profile.unique()));e=e[e.profile==profile]
    if e.empty:st.info('Sin coincidencias');return
    stage=st.selectbox('Etapa',sorted(e.stage.unique()));e=e[e.stage==stage].sort_values('close_ms');show=st.checkbox('Mostrar POST y excursiones',False);pre=st.slider('Velas PRE',30,200,80);post=st.slider('Velas POST del gráfico',1,120,30) if show else 0
    cols=[x for x in ['close_ms','stage','move_pct','pump_pct','impulse_atr','impulse_percentile','impulse_robust_z','impulse_rv','height_atr','delta_rsi','speed_ratio','volume_slot_rel'] if x in e]
    if show:cols += [x for x in e if x.startswith(('mfe_','mae_','return_'))]
    view=e[cols].copy();view['close_ms']=pd.to_datetime(view.close_ms,unit='ms',utc=True);st.dataframe(view,use_container_width=True)
    e=e.reset_index(drop=True);n=st.number_input('Caso',min_value=1,max_value=len(e),value=1,step=1,key=f'case_{run}_{symbol}_{side}_{tf}_{kind}_{stage}_{len(e)}');row=e.iloc[int(n)-1];b,t=load_bars(s['dataset'],symbol,tf,s['source_hashes'][symbol]);st.plotly_chart(chart(b,t,row,show,pre,post),use_container_width=True)
    if show:st.dataframe(pd.DataFrame([{'horizon_min':h,'mfe_pct':row.get(f'mfe_{h}'),'mae_pct':row.get(f'mae_{h}'),'return_pct':row.get(f'return_{h}')} for h in s['horizons']]),use_container_width=True)
if __name__=='__main__':main()
