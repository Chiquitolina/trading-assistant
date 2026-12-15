"""Independent V1.2 viewer; reconstructs ledger for selected matrix row."""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_v1_matrix as m
from engine.live.data.quant_features_lux_micro_exhaustion_v12 import masks,checked
from dashboard.views.quant_features_lux_micro_retest_v11_view import chart,utc

def make_chart(b,root,events,row,tf,pre,show,flow=None):
    # Avoid empty date axis when flow unavailable in selected range.
    if flow is not None:
        lo=root.signal_ms-pre*60*v.MIN;hi=row.exit_ms+15*v.MIN if show else row.decision_ms
        if not flow.loc[flow.close_ms.between(lo,hi),'valid'].any():flow=None
    fig=chart(b,root,events,row,tf,pre,show,flow)
    fig.update_xaxes(type='date',rangeslider_visible=False)
    if np.isfinite(row.room_target):
        end=max(row.decision_ms,row.exit_ms) if show else row.decision_ms
        # Marker at decision; line only extends into POST if enabled.
        fig.add_trace(go.Scatter(x=utc([row.decision_ms,end]),y=[row.room_target]*2,mode='markers+lines',name='Obstáculo ROOM al decidir',line=dict(color='#e0a044',dash='dot')),row=1,col=1)
    return fig

def main():
    import streamlit as st
    ap=argparse.ArgumentParser();ap.add_argument('--pilot',required=True);ap.add_argument('--retest',required=True);ap.add_argument('--run',required=True);ap.add_argument('--flow');a=ap.parse_args();p,r,o=map(Path,(a.pilot,a.retest,a.run));st.set_page_config(page_title='LUX MICRO V1.2',layout='wide');st.title('LUX MICRO V1.2 · Structural Exhaustion & Recovery')
    @st.cache_data(show_spinner=False)
    def load(p,r,o,signature,flowpath):
        p,r,o=map(Path,(p,r,o));man=checked(o);rm=checked(r);checked(p);assert v.sha(p/'manifest.json') in man['parents'].values() and v.sha(r/'manifest.json') in man['parents'].values();b=pd.read_csv(p/'bars_1m.csv.gz');e=pd.read_csv(o/'features.csv.gz');mat=pd.read_csv(o/'matrix.csv.gz');roots=pd.read_csv(r/'roots.csv.gz');events=pd.read_csv(r/'signals.csv.gz');f=None
        if flowpath:
            fp=Path(flowpath);fn='strict_flow.csv.gz' if rm['flow_mode']=='STRICT' else 'direct_flow.csv.gz';assert v.sha(fp/fn)==rm['flow_hashes'][fn];f=pd.read_csv(fp/fn)
        return man,b,e,mat,roots,events,f
    man,b,e,mat,roots,events,f=load(str(p),str(r),str(o),(o/'manifest.json').stat().st_mtime_ns,a.flow)
    st.caption('BTCUSDT · 30 días exploratorios · Estructura 5m congelada · UTC · x1, 1 slot. Flujo opcional solo visual, no filtro V1.2.')
    with st.expander('Ranking exploratorio · ambos períodos positivos en estrés, ≥10 trades por período',expanded=True):
        keys=['cohort','trigger_tf','rule','direction','tp','sl','te'];z=mat[mat.cost=='stress'].pivot(index=keys,columns='period',values=['return_pct','executed']);z=z[(z[('return_pct','DEV')]>0)&(z[('return_pct','CHECK')]>0)&(z[('executed','DEV')]>=10)&(z[('executed','CHECK')]>=10)].sort_values(('return_pct','CONTINUOUS'),ascending=False);z.columns=['_'.join(x) for x in z.columns];st.dataframe(z.reset_index(),width='stretch');st.caption('Selección retrospectiva, no holdout independiente.')
    c=st.selectbox('Contexto',list(masks(e)),index=list(masks(e)).index('ROOM_CLIMAX'));z=mat[mat.cohort==c];tf=st.radio('TF confirmación',sorted(z.trigger_tf.unique()),index=len(z.trigger_tf.unique())-1,horizontal=True);z=z[z.trigger_tf==tf];rules=sorted(z.rule.unique());rule=st.selectbox('Entrada',rules,index=rules.index('TOUCH') if 'TOUCH' in rules else 0);z=z[z.rule==rule];d=st.radio('Sentido',sorted(z.direction.unique()),format_func=lambda d:'LONG' if d==1 else 'SHORT',horizontal=True);z=z[z.direction==d];pers=sorted(z.period.unique());per=st.radio('Período',pers,index=pers.index('CONTINUOUS') if 'CONTINUOUS' in pers else 0,horizontal=True);cost=st.radio('Costes',['base','stress'],index=1,horizontal=True);z=z[(z.period==per)&(z.cost==cost)];tes=sorted(z.te.unique());te=st.selectbox('Time Exit (min)',tes,index=tes.index(60) if 60 in tes else 0);a0=z[z.te==te];options=sorted(set(zip(a0.tp,a0.sl)));tp,sl=st.selectbox('TP / SL %',options,format_func=lambda x:'Solo Time Exit' if x==(0.,0.) else f'{x[0]} / -{x[1]}');s=a0[(a0.tp==tp)&(a0.sl==sl)].iloc[0]
    cols=st.columns(4);cols[0].metric('Retorno',f'{s.return_pct:.2f}%');cols[1].metric('Trades',int(s.executed));cols[2].metric('Expectativa',f'{s.mean_net_pct:.3f}%');cols[3].metric('DD contable',f'{s.book_dd_pct:.2f}%')
    q=e[masks(e)[c]&(e.trigger_tf==tf)&(e.rule==rule)&(e.direction==d)];q=q if per=='CONTINUOUS' else q[q.period==per];q=q.sort_values(['entry_ms','event_id']).reset_index(drop=True);ds=q.direction.to_numpy();en,ex,mins,reason,amb,mfe,mae=m.outcomes(m.path_arrays(b,q,120),ds,tp,sl,te);ix=m.choose(q.entry_ms.to_numpy(),q.entry_ms.to_numpy()+mins*v.MIN);ledger=m.ledger(q,ix,m.net_pct(en,ex,ds,*m.COSTS[cost]),ex,en,mins,reason,amb,mfe,mae).assign(tp=tp,sl=sl)
    assert len(ix)==s.executed and np.isclose((ledger.loc[ledger.executed,'equity'].iloc[-1]/1000-1)*100,s.return_pct) if len(ix) else s.executed==0
    tabs=st.tabs(['Visor','Equity y salidas','Auditoría'])
    with tabs[0]:
        mode=st.radio('Casos',['Ejecutados','Todos','Omitidos'],horizontal=True);zz=ledger if mode=='Todos' else ledger[ledger.executed==(mode=='Ejecutados')]
        if len(zz):
            i=st.selectbox('Evento',list(zz.index),format_func=lambda i:f'{utc(zz.loc[i,"decision_ms"])} · {zz.loc[i,"net_pct"]:+.3f}% · '+('ejecutada' if zz.loc[i,'executed'] else 'hipotética'));row=zz.loc[i];root=roots[roots.event_id==row.root_id].iloc[0];ev=events[(events.root_id==row.root_id)&(events.trigger_tf==tf)];pre=st.select_slider('PRE horas',[1,2,4,6,12,24],value=6);show=st.checkbox('Mostrar POST',True);st.plotly_chart(make_chart(v.aggregate(b,5),root,ev,row,5,pre,show,f),width='stretch');st.plotly_chart(make_chart(v.aggregate(b,int(tf)),root,ev,row,int(tf),min(pre,2),show),width='stretch')
            st.dataframe(pd.DataFrame({'variable':['PRE 30m','PRE 60m','PRE 120m','PRE 240m','PRE RSI min60','PRE RSI max60','Clímax volumen','ROOM %','Divergencia RSI reciente'],'valor':[row.pre_ret30,row.pre_ret60,row.pre_ret120,row.pre_ret240,row.pre_rsi_min60,row.pre_rsi_max60,row.pre_vol_climax60,row.room_decision_pct,row.pre_div_recent]}),width='stretch')
            if show:st.write({'MFE observado %':row.mfe_observed_pct,'MAE observado %':row.mae_observed_pct,'Salida':row.reason})
            st.caption('PRE se corta al cierre anterior a la ruptura. ROOM es obstáculo conocido al decidir; panel Delta omitido si no hay datos válidos. No confundir flujo faltante con cero.')
    with tabs[1]:
        tr=ledger[ledger.executed];st.plotly_chart(go.Figure(go.Scatter(x=utc(tr.exit_ms),y=tr.equity)).update_layout(template='plotly_dark',title='Equity contable'),width='stretch');st.dataframe(z.sort_values('return_pct',ascending=False),width='stretch');st.dataframe(ledger,width='stretch');st.download_button('Exportar operaciones',ledger.to_csv(index=False),'v12_ledger.csv')
    with tabs[2]:st.json(man)
if __name__=='__main__':main()
