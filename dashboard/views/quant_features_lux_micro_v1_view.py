"""Standalone Streamlit research view. Run on research port; no production imports."""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_v1_matrix as mx

def utc(s):return pd.to_datetime(s,unit='ms',utc=True)
def chart(b,e,tf,pre,post,show_post=True):
    first=e.signal_ms-pre*v.MIN;last=e.signal_ms+post*v.MIN if show_post else e.signal_ms;z=b[b.close_ms.between(first,last)]
    f=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.78,.22],vertical_spacing=.04)
    f.add_trace(go.Candlestick(x=utc(z.close_ms),open=z.open,high=z.high,low=z.low,close=z.close,name=f'OHLC {tf}m'),row=1,col=1);f.add_trace(go.Bar(x=utc(z.close_ms),y=z.quote_volume,name='Quote volume'),row=2,col=1)
    f.add_hrect(y0=e.low,y1=e.high,fillcolor='#7497c5',opacity=.2,line_width=0,row=1,col=1);f.add_hline(y=e.center,line_color='#7497c5',line_dash='dot',row=1,col=1)
    f.add_trace(go.Scatter(x=[utc(e.signal_ms)],y=[e.close],mode='markers',name='Decisión',marker=dict(color='#e8b35d',size=10)),row=1,col=1)
    if show_post and 'entry_price' in e:
        f.add_trace(go.Scatter(x=utc([e.entry_ms,e.exit_ms]),y=[e.entry_price,e.exit_price],mode='markers+lines',name='Entrada/salida',marker=dict(size=10)),row=1,col=1)
        for price,label,col in [(e.entry_price*(1+e.direction*e.tp/100),'TP','#299879'),(e.entry_price*(1-e.direction*e.sl/100),'SL','#d06568')]:
            if e.tp and e.sl:f.add_hline(y=price,line_color=col,line_dash='dot',annotation_text=label,row=1,col=1)
    f.update_layout(template='plotly_dark',height=490,xaxis_rangeslider_visible=False,margin=dict(l=25,r=15,t=25,b=10));return f

def render(st,root):
    root=Path(root);st.title('LUX MICRO · Estrategias y cartera');st.caption('BTCUSDT · estructuras nativas · ejecución 1m · investigación offline sin leverage')
    @st.cache_data(show_spinner=False)
    def read(root,signature):
        r=Path(root);manifest=json.loads((r/'manifest.json').read_text());
        for n,h in manifest['hashes'].items():
            if v.sha(r/n)!=h:raise ValueError('Hash mismatch '+n)
        return manifest,json.loads((r/'plan.json').read_text()),*[pd.read_csv(r/n) for n in ('matrix.csv.gz','baseline_robustness.csv','signal_audit.csv.gz','bars_native.csv.gz','bars_1m.csv.gz','levels.csv.gz','contacts.csv.gz')]
    try:man,plan,m,rob,e,b,b1,l,c=read(str(root),(root/'manifest.json').stat().st_mtime_ns)
    except Exception as err:st.error(str(err));return
    k=st.columns(4);k[0].metric('TF nativo',f"{plan['tf']}m");k[1].metric('Niveles',f"{man['levels']:,}");k[2].metric('Contactos',f"{man['contacts']:,}");k[3].metric('Simulaciones',f"{man['matrix_rows']:,}")
    st.warning('Exploratorio, sin validación independiente. Flujo no evaluable; proxies OHLCV. DD contable, no MTM. No operar.')
    tabs=st.tabs(['Estrategia y simulador','Atlas estructural','Comparador','Auditoría','Ranking DEV'])
    with tabs[0]:
        rr=st.selectbox('Familia',sorted(m.rule.unique()));d=st.radio('Sentido',[1,-1],format_func=lambda x:'LONG' if x==1 else 'SHORT',horizontal=True);period=st.radio('Período',['CONTINUOUS','DEV','CHECK'],horizontal=True);cost=st.radio('Coste',['base','stress'],horizontal=True)
        a=m[(m.rule==rr)&(m.direction==d)&(m.period==period)&(m.cost==cost)];te=st.selectbox('Time exit (min)',sorted(a.te.unique()),index=list(sorted(a.te.unique())).index(30));bare=st.checkbox('Solo time exit');choices=sorted(x for x in a.tp.unique() if x>0);tp=0. if bare else st.selectbox('TP %',choices,index=choices.index(.5));sl=0. if bare else st.selectbox('SL %',choices,index=choices.index(.5));z=a[(a.te==te)&(a.tp==tp)&(a.sl==sl)].iloc[0]
        k=st.columns(4);k[0].metric('Retorno',f'{z.return_pct:.2f}%');k[1].metric('Trades',int(z.executed));k[2].metric('Expectativa',f'{z.mean_net_pct:.3f}%');k[3].metric('DD contable',f'{z.book_dd_pct:.2f}%');h=a[(a.te==te)&(a.tp>0)].pivot(index='sl',columns='tp',values='return_pct');st.plotly_chart(go.Figure(go.Heatmap(z=h.to_numpy(),x=h.columns,y=h.index,colorscale='RdYlGn',zmid=0,colorbar=dict(title='%'))).update_layout(template='plotly_dark',title='Matriz TP / SL',xaxis_title='TP %',yaxis_title='SL %'),use_container_width=True)
        q=e[(e.evaluable)&(e.rule==rr)&(e.direction==d)].copy();q=q if period=='CONTINUOUS' else q[q.period==period];q=q.sort_values(['entry_ms','event_id']).reset_index(drop=True)
        if len(q):
            paths=mx.path_arrays(b1,q,240);en,ex,mins,reason,amb,mfe,mae=mx.outcomes(paths,q.direction.to_numpy(),tp,sl,te);ret=mx.net_pct(en,ex,q.direction.to_numpy(),*mx.COSTS[cost]);ix=mx.choose(q.entry_ms.to_numpy(),q.entry_ms.to_numpy()+mins*v.MIN);ledger=mx.ledger(q,ix,ret,ex,en,mins,reason,amb,mfe,mae);ledger['tp']=tp;ledger['sl']=sl;tr=ledger[ledger.executed];st.plotly_chart(go.Figure(go.Scatter(x=utc(tr.exit_ms),y=tr.equity,mode='lines',name='Equity')).update_layout(template='plotly_dark',title='Equity contable'),use_container_width=True);st.dataframe(ledger[['event_id','executed','net_pct','reason','exit_min','volume_ratio','room_pct']],use_container_width=True);st.download_button('Exportar ledger',ledger.to_csv(index=False),'micro_ledger.csv');event=st.selectbox('Evento',list(ledger.index),format_func=lambda i:f"{utc(ledger.loc[i,'signal_ms'])} · {ledger.loc[i,'net_pct']:.3f}% · {'ejecutada' if ledger.loc[i,'executed'] else 'omitida'}");row=ledger.loc[event];pre=st.select_slider('PRE horas',[1,2,4,6,12,24],value=2);show=st.checkbox('Mostrar POST',True);st.plotly_chart(chart(b,row,plan['tf'],pre*60,te+5,show),use_container_width=True)
            if show:st.plotly_chart(chart(b1,row,1,5,te+5,True),use_container_width=True)
    with tabs[1]:
        st.caption('Zonas de rango históricas y clusters. No todos estaban activos simultáneamente.');st.dataframe(l,use_container_width=True);st.dataframe(c[['contact_ms','level_id','family','episode_id','volume_ratio','room_pct','compression_120','rsi_6']],use_container_width=True);st.download_button('Contactos CSV',c.to_csv(index=False),'contacts.csv')
    with tabs[2]:st.dataframe(rob[rob.period=='CONTINUOUS'][['rule','direction','cost','executed','return_pct','mean_net_pct','book_dd_pct','no_best_day_pct','bootstrap_p025','bootstrap_p975']],use_container_width=True)
    with tabs[3]:st.json(plan);st.json(man);st.dataframe(e[~e.evaluable],use_container_width=True)
    with tabs[4]:st.caption('Orden solo por DEV bajo estrés. CHECK no es holdout ciego.');st.dataframe(pd.read_csv(root/'ranking_dev_stress.csv.gz'),use_container_width=True)

def main():
    import streamlit as st
    ap=argparse.ArgumentParser();ap.add_argument('--run',required=True);a=ap.parse_args();st.set_page_config(page_title='LUX MICRO',layout='wide');render(st,a.run)
if __name__=='__main__':main()
