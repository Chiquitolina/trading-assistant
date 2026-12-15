"""Standalone V1.1 research viewer; no production integration."""
import argparse,json
from pathlib import Path
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_v1_matrix as m

def utc(x):return pd.to_datetime(x,unit='ms',utc=True)
def chart(b,root,events,selected,tf,pre,show,flow=None):
    lo=root.signal_ms-pre*60*v.MIN;hi=selected.exit_ms+15*v.MIN if show else selected.decision_ms
    z=b[b.close_ms.between(lo,hi)].copy();r=v.wilder(b.close.to_numpy(),6);z['rsi6']=r[z.index];n=4 if flow is not None and tf==5 else 3
    fig=make_subplots(rows=n,cols=1,shared_xaxes=True,row_heights=[.61,.15,.13,.11] if n==4 else [.67,.17,.16],vertical_spacing=.025)
    fig.add_trace(go.Candlestick(x=utc(z.close_ms),open=z.open,high=z.high,low=z.low,close=z.close,name=f'OHLC {tf}m'),row=1,col=1)
    fig.add_trace(go.Bar(x=utc(z.close_ms),y=z.quote_volume,name='Volumen USDT'),row=2,col=1);fig.add_trace(go.Scatter(x=utc(z.close_ms),y=z.rsi6,name='RSI6',line=dict(color='#a78bfa')),row=3,col=1)
    for a in (15,85):fig.add_hline(y=a,line_dash='dot',line_color='#808080',row=3,col=1)
    if n==4:
        ff=flow[flow.close_ms.between(lo,hi)].copy();ff.loc[~ff.valid,'delta_quote']=np.nan
        fig.add_trace(go.Bar(x=utc(ff.close_ms),y=ff.delta_quote,name='Delta USDT (válido)',marker_color=np.where(ff.delta_quote>=0,'#299879','#dc6060')),row=4,col=1)
    left=max(lo,int(root.level_first_known_ms));fig.add_shape(type='rect',x0=utc(left),x1=utc(hi),y0=root.low,y1=root.high,fillcolor='#7497c5',opacity=.19,line_width=0,row=1,col=1)
    fig.add_shape(type='line',x0=utc(left),x1=utc(hi),y0=root.center,y1=root.center,line=dict(color='#7497c5',dash='dot'),row=1,col=1)
    for field,label,col in [('first_anchor_ms','Primer ancla','#a3a3a3'),('level_first_known_ms','Nivel conocido','#7497c5'),('signal_ms','Ruptura','#e0a044')]:
        t=int(root[field]);
        if lo<=t<=hi:fig.add_trace(go.Scatter(x=[utc(t)],y=[root.center],mode='markers',name=label,marker=dict(color=col,size=10,symbol='diamond')),row=1,col=1)
    ev=events[events.decision_ms<=hi]
    if not show:ev=ev[ev.decision_ms<=selected.decision_ms]
    for rule,g in ev.groupby('rule'):
        if rule=='BREAK':continue
        fig.add_trace(go.Scatter(x=utc(g.decision_ms),y=g.close,mode='markers',name=rule,marker=dict(size=9),hovertemplate='%{x}<br>%{y}<extra>'+rule+'</extra>'),row=1,col=1)
    if show:
        lab='Ejecutada' if selected.executed else 'Hipotética (omitida)';fig.add_trace(go.Scatter(x=utc([selected.entry_ms,selected.exit_ms]),y=[selected.entry_price,selected.exit_price],mode='markers+lines',name=lab,line=dict(color='#a78bfa',dash='solid' if selected.executed else 'dash')),row=1,col=1)
        for pct,d,lab,col in [(selected.tp,selected.direction,'TP','#299879'),(selected.sl,-selected.direction,'SL','#dc6060')]:
            if pct:fig.add_hline(y=selected.entry_price*(1+d*pct/100),line_color=col,line_dash='dot',annotation_text=lab,row=1,col=1)
    fig.update_layout(template='plotly_dark',height=760 if n==4 else 650,xaxis_rangeslider_visible=False,margin=dict(l=25,r=15,t=20,b=10));return fig

def main():
    import streamlit as st
    ap=argparse.ArgumentParser();ap.add_argument('--pilot',required=True);ap.add_argument('--run',required=True);ap.add_argument('--flow');ap.add_argument('--context');a=ap.parse_args();p=Path(a.pilot);o=Path(a.run);st.set_page_config(page_title='LUX MICRO V1.1 Retest',layout='wide');st.title('LUX MICRO V1.1 · Retest & Structural Confirmation')
    @st.cache_data(show_spinner=False)
    def load(p,o,signature,flowpath):
        p=Path(p);o=Path(o);man=json.loads((o/'manifest.json').read_text());assert man['parent_manifest']==v.sha(p/'manifest.json')
        for n,h in man['hashes'].items():assert v.sha(o/n)==h,n
        b=pd.read_csv(p/'bars_1m.csv.gz');e=pd.read_csv(o/'signals.csv.gz');r=pd.read_csv(o/'roots.csv.gz');mat=pd.read_csv(o/'matrix.csv.gz');rob=pd.read_csv(o/'robustness.csv');f=None
        if flowpath:
            fp=Path(flowpath);fn='strict_flow.csv.gz' if man['flow_mode']=='STRICT' else 'direct_flow.csv.gz';assert man['flow_hashes'][fn]==v.sha(fp/fn);f=pd.read_csv(fp/fn)
        return man,b,e,r,mat,rob,f
    man,b,e,r,mat,rob,f=load(str(p),str(o),(o/'manifest.json').stat().st_mtime_ns,a.flow);st.caption('Estructura 5m congelada · confirmación por cierre 5/3/1m · datos UTC · exploratorio, no validación independiente')
    cols=st.columns(4);cols[0].metric('Rupturas raíz',man['root_count']);cols[1].metric('Señales',man['signals']);cols[2].metric('Matriz',man['matrix_rows']);cols[3].metric('Flujo',man['flow_mode'])
    context=None
    if a.context:
        cp=Path(a.context);cm=json.loads((cp/'manifest.json').read_text());assert cm['parent_retest_manifest']==v.sha(o/'manifest.json');assert all(v.sha(cp/n)==h for n,h in cm['hashes'].items());context=pd.read_csv(cp/'context_signals.csv.gz');e=e.merge(context[['event_id','room_decision_pct','room_obstacles','b_micro','b_comp120']],on='event_id',validate='one_to_one');mat=pd.concat([mat,pd.read_csv(cp/'context_matrix.csv.gz')],ignore_index=True)
    cohort=st.selectbox('Universo',list(mat.cohort.unique()));tf=st.radio('TF confirmación',sorted(mat[mat.cohort==cohort].trigger_tf.unique()),horizontal=True);a0=mat[(mat.cohort==cohort)&(mat.trigger_tf==tf)];rule=st.selectbox('Entrada',sorted(a0.rule.unique()));a0=a0[a0.rule==rule];d=st.radio('Sentido',sorted(a0.direction.unique()),format_func=lambda x:'LONG' if x==1 else 'SHORT',horizontal=True);a0=a0[a0.direction==d];per=st.radio('Período',sorted(a0.period.unique()),horizontal=True);cost=st.radio('Coste',['base','stress'],horizontal=True);a0=a0[(a0.period==per)&(a0.cost==cost)];te=st.selectbox('Time exit (min)',sorted(a0.te.unique()),index=sorted(a0.te.unique()).index(30));available=a0[a0.te==te];choices=sorted(set(zip(available.tp,available.sl)));tp,sl=st.selectbox('TP / SL %',choices,index=choices.index((.5,.5)) if (.5,.5) in choices else 0,format_func=lambda z:'Solo Time Exit' if z==(0.,0.) else f'{z[0]} / −{z[1]}');s=available[(available.tp==tp)&(available.sl==sl)].iloc[0]
    k=st.columns(4);k[0].metric('Retorno',f'{s.return_pct:.2f}%');k[1].metric('Trades',int(s.executed));k[2].metric('Expectativa',f'{s.mean_net_pct:.3f}%');k[3].metric('DD contable',f'{s.book_dd_pct:.2f}%')
    tabs=st.tabs(['Visor de retest','Matriz y equity','Comparación','Auditoría'])
    q=e[(e.trigger_tf==tf)&(e.rule==rule)&(e.direction==d)].copy();q=q if per=='CONTINUOUS' else q[q.period==per];
    if cohort=='B_MICRO':q=q[q.b_micro]
    if cohort=='B_COMP_120':q=q[q.b_comp120]
    if cohort=='PIVOT_CLUSTER':q=q[q.family=='PIVOT_CLUSTER']
    if cohort=='ROOM_GE_0_5':q=q[q.room_decision_pct>=.5]
    q=q.sort_values(['entry_ms','event_id']).reset_index(drop=True);paths=m.path_arrays(b,q,120);en,ex,mins,reason,amb,mfe,mae=m.outcomes(paths,q.direction.to_numpy(),tp,sl,te);ret=m.net_pct(en,ex,q.direction.to_numpy(),*m.COSTS[cost]);ix=m.choose(q.entry_ms.to_numpy(),q.entry_ms.to_numpy()+mins*v.MIN);ledger=m.ledger(q,ix,ret,ex,en,mins,reason,amb,mfe,mae).assign(tp=tp,sl=sl)
    with tabs[0]:
        filt=st.radio('Casos',['Todos','Ejecutados','Omitidos'],horizontal=True);z=ledger if filt=='Todos' else ledger[ledger.executed==(filt=='Ejecutados')];
        if len(z):
            i=st.selectbox('Evento',list(z.index),format_func=lambda j:f'{utc(z.loc[j,"decision_ms"])} · {z.loc[j,"net_pct"]:+.3f}% · '+('ejecutada' if z.loc[j,'executed'] else 'hipotética'));row=z.loc[i];root=r[r.event_id==row.root_id].iloc[0];ev=e[(e.root_id==row.root_id)&(e.trigger_tf==tf)];pre=st.select_slider('PRE horas',[1,2,4,6,12,24],value=6);show=st.checkbox('Mostrar POST',True);st.plotly_chart(chart(v.aggregate(b,5),root,ev,row,5,pre,show,f),width='stretch');st.plotly_chart(chart(v.aggregate(b,int(tf)),root,ev,row,int(tf),min(pre,2),show),width='stretch');st.dataframe(ev[ev.decision_ms<=row.decision_ms] if not show else ev,width='stretch');st.caption('ROOM de ruptura y, si se cargó contexto, ROOM al decidir. Las marcas son cierres, no fills intravela.')
    with tabs[1]:
        h=a0[(a0.te==te)&(a0.tp>0)].pivot(index='sl',columns='tp',values='return_pct');st.plotly_chart(go.Figure(go.Heatmap(z=h.to_numpy(),x=h.columns,y=h.index,colorscale='RdYlGn',zmid=0)).update_layout(template='plotly_dark',xaxis_title='TP %',yaxis_title='SL %'),width='stretch');tr=ledger[ledger.executed];st.plotly_chart(go.Figure(go.Scatter(x=utc(tr.exit_ms),y=tr.equity)).update_layout(template='plotly_dark',title='Equity contable'),width='stretch');st.dataframe(ledger,width='stretch');st.download_button('Exportar operaciones',ledger.to_csv(index=False),'retest_ledger.csv')
    with tabs[2]:
        st.dataframe(mat[(mat.cohort==cohort)&(mat.period==per)&(mat.cost==cost)&(mat.te==te)&(mat.tp==tp)&(mat.sl==sl)].sort_values('return_pct',ascending=False),width='stretch');st.dataframe(rob,width='stretch');
        if a.context:st.dataframe(pd.read_csv(Path(a.context)/'paired_diagnostic.csv'),width='stretch');st.caption('Comparación pareada condicionada a retest posterior: diagnóstico retrospectivo, no cartera ejecutable.')
    with tabs[3]:st.json(man);st.dataframe(pd.read_csv(o/'episodes.csv.gz'),width='stretch')
if __name__=='__main__':main()
