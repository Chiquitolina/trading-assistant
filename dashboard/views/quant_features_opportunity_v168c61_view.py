"""Read-only C61 viewer. Verified ledger, nearest frozen bands and independent POST audit."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_opportunity_v168c61 import VERSION,checked,bars,M
from engine.live.data.quant_features_portfolio_v168c5 import sha
from engine.live.data.rsi_market_history_v351 import load_symbol
from engine.live.data.rsi_pump_divergence_v2 import wilder,valid_ohlcv


def make_chart(grid,origin,row,levels,tf,pre_minutes,post_minutes,show_post=True):
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots
    t=int(row.close_ms);entry=int(row.entry_ms);end=entry+post_minutes*M if show_post else t
    start=t-pre_minutes*M;a,e=bars(grid,origin,tf)
    rsi=wilder(a[:,3],6);rsi9=wilder(a[:,3],9);rsi14=wilder(a[:,3],14);rsi21=wilder(a[:,3],21)
    # No partial HTF candle, including at the right boundary of a PRE-only chart.
    use=(e>start)&(e<=end);x=pd.to_datetime(e[use]-tf*M,unit='ms',utc=True);b=a[use]
    dt=lambda q:pd.to_datetime(int(q),unit='ms',utc=True)
    fig=make_subplots(rows=3,cols=1,shared_xaxes=True,row_heights=[.64,.20,.16],vertical_spacing=.035)
    fig.add_trace(go.Candlestick(x=x,open=b[:,0],high=b[:,1],low=b[:,2],close=b[:,3],name='Precio'),row=1,col=1)
    fig.add_trace(go.Bar(x=x,y=b[:,5],name='Volumen quote',marker_color=np.where(b[:,3]>=b[:,0],'#39a881','#ca6666')),row=3,col=1)
    for v,n in [(rsi,6),(rsi9,9),(rsi14,14),(rsi21,21)]:fig.add_trace(go.Scatter(x=x,y=v[use],name=f'RSI {n}',mode='lines',connectgaps=False),row=2,col=1)
    for q in [15,85]:fig.add_hline(y=q,row=2,col=1,line_dash='dot',line_color='gray')
    pivot_bars={}
    for v in levels.itertuples():
        if v.known_ms>t:raise ValueError('Future level in PRE chart')
        color='#2aa87e' if v.role=='SUPPORT' else '#d47575' if v.role=='RESISTANCE' else '#bb9c54'
        dash='dash' if v.method=='HLL_NATIVE' else 'dot' if v.method.endswith('_SHIFT') else 'solid'
        begin=max(start,int(v.known_ms));finish=end
        if begin>=finish:continue
        fig.add_shape(type='rect',x0=dt(begin),x1=dt(finish),y0=v.low,y1=v.high,fillcolor=color,opacity=.12,line=dict(color=color,width=1,dash=dash),row=1,col=1)
        fig.add_trace(go.Scatter(x=[dt(begin),dt(finish)],y=[v.center,v.center],name=f'{v.method} {v.level_tf}m {v.role}',mode='lines',line=dict(color=color,dash=dash,width=1),hovertemplate=f'{v.level_id}<br>Confirmado: {dt(v.known_ms)}<br>%{{y:.8g}}<extra></extra>'),row=1,col=1)
        if not v.method.endswith('_SHIFT') and hasattr(v,'pivot1_ms'):
            ltf=int(v.level_tf)
            if ltf not in pivot_bars:pivot_bars[ltf]=bars(grid,origin,ltf)
            pb,pe=pivot_bars[ltf];px=[];py=[]
            for ptime in [v.pivot1_ms,v.pivot2_ms]:
                if pd.isna(ptime) or not start<=ptime<=t:continue
                j=int(np.searchsorted(pe,int(ptime)+ltf*M))
                if j<len(pe) and pe[j]==int(ptime)+ltf*M and valid_ohlcv(pb[j:j+1])[0]:px.append(dt(ptime));py.append(pb[j,1 if v.origin=='HIGH' else 2])
            if px:fig.add_trace(go.Scatter(x=px,y=py,mode='markers',name='Pivotes '+v.level_id,marker=dict(color=color,size=8,symbol='circle-open'),showlegend=False,hovertemplate='Pivote físico %{x}<br>%{y:.8g}<extra></extra>'),row=1,col=1)
        if show_post and pd.notna(v.touch_ms):fig.add_trace(go.Scatter(x=[dt(v.touch_ms)],y=[v.high if v.role=='SUPPORT' else v.low],mode='markers',marker=dict(symbol='x',color=color,size=8),name=f'Contacto {v.level_tf}m',showlegend=False),row=1,col=1)
    # H1/H2 are source candle close stamps: draw at open of original TF candle,
    # using its actual low for LONG and high for SHORT.
    orig,e0=bars(grid,origin,int(row.tf));anchors=[]
    for c,label in [('anchor_ms','L1' if row.direction=='LONG' else 'H1'),('h2_ms','L2' if row.direction=='LONG' else 'H2')]:
        v=row.get(c,np.nan)
        if pd.isna(v) or v>t:continue
        j=int(np.searchsorted(e0,v));
        if j<len(e0) and e0[j]==v and valid_ohlcv(orig[j:j+1])[0] and start<=v-int(row.tf)*M<=end:
            anchors.append((dt(v-int(row.tf)*M),orig[j,2 if row.direction=='LONG' else 1],label))
    if anchors:fig.add_trace(go.Scatter(x=[v[0] for v in anchors],y=[v[1] for v in anchors],text=[v[2] for v in anchors],mode='lines+markers+text',textposition='bottom center',name='Extremos de divergencia',line=dict(color='#659bee',dash='dash')),row=1,col=1)
    fig.add_vline(x=dt(t),line_color='#e1b458',line_dash='dash',row='all',col=1)
    if show_post:
        state='Ejecutada' if row.decision=='Ejecutada' else 'Hipotética (omitida)'
        fig.add_trace(go.Scatter(x=[dt(entry),dt(row.exit_bar_open_ms)],y=[row.entry_price,row.exit_price],mode='markers+lines',name=state,marker=dict(size=11,symbol=['triangle-up','x'],color=['#4f95df','#e4aa46']),line=dict(dash='dot',color='#6494cc')),row=1,col=1)
        sign=1 if row.direction=='LONG' else -1
        for n,price,color in [('TP',row.entry_price*(1+sign*row.tp_pct/100),'#2aa87e'),('SL',row.entry_price*(1-sign*row.sl_pct/100),'#d47575')]:
            fig.add_trace(go.Scatter(x=[dt(entry),dt(row.capital_libre_ms)],y=[price,price],mode='lines',name=n,line=dict(color=color,dash='dot')),row=1,col=1)
    fig.update_layout(height=850,xaxis_rangeslider_visible=False,hovermode='x unified',legend=dict(orientation='h'),margin=dict(l=10,r=15,t=25,b=15))
    fig.update_yaxes(range=[0,100],row=2,col=1);fig.update_xaxes(range=[dt(start),dt(end)])
    return fig


def render(root):
    import streamlit as st
    root=Path(root).resolve();st.subheader('Opportunity Selection & Horizontal Audit · C.6.1')
    st.caption('Reproducción exacta de C.5. Horizontales congelados al cierre de señal. El POST y las decisiones del simulador no son características PRE. Investigación retrospectiva de noviembre.')
    folders=[]
    for p in sorted(root.parent.iterdir()):
        if not p.is_dir() or (p/'RUNNING').exists() or not (p/'summary.json').is_file():continue
        try:m=json.loads((p/'summary.json').read_text())
        except (OSError,ValueError):continue
        if m.get('version')==VERSION and m.get('phase')=='COMPLETE' and m.get('source_sha256')==sha(root/'summary.json'):folders.append(p)
    if not folders:st.info('Ejecutá primero el motor offline C.6.1.');return
    p=st.selectbox('Corrida C.6.1',folders,format_func=lambda x:x.name);m=json.loads((p/'summary.json').read_text())
    def read(name):return pd.read_csv(checked(p,m,name))
    try:
        pre=read('pre.csv.gz');ledger=read('ledger.csv.gz');ops=pre.merge(ledger,on='op_id',validate='one_to_one');z=read('levels.csv.gz');cov=read('level_coverage.csv.gz')
    except (ValueError,OSError,KeyError) as exc:st.error(str(exc));return
    st.caption(f"{m['opportunities']} oportunidades de las seis poblaciones; pueden compartir señales físicas. No sumar retornos entre poblaciones.")
    pop=st.selectbox('Población',list(dict.fromkeys(ops.population)));period=st.selectbox('Período',['check','dev','Ambos'])
    q=ops[ops.population.eq(pop)].copy()
    if period!='Ambos':q=q[q.periodo.eq(period)]
    group=q.groupby('decision').agg(n=('op_id','size'),retorno_medio_pct=('neto_pct','mean'),positivos_pct=('neto_pct',lambda v:100*v.gt(0).mean()),aporte_cuenta_pct=('aporte_neto','sum')).reset_index();st.dataframe(group.round(4),use_container_width=True)
    mode=st.radio('Vista C.6.1',['Operaciones y gráfico','Auditoría estadística de horizontales','Room y retorno','Características PRE','Reconciliación C.5'],horizontal=True)
    def filtered(d):
        d=d[d.population.eq(pop)]
        return d if period=='Ambos' else d[d.periodo.eq(period)]
    if mode!='Operaciones y gráfico':
        names={'Auditoría estadística de horizontales':['level_stats.csv','paired_stats.csv','level_daily.csv'],'Room y retorno':['room_stats.csv'],'Características PRE':['pre_diagnostics.csv'],'Reconciliación C.5':['reconciliation.csv','exclusions.csv']}
        try:
            if mode=='Auditoría estadística de horizontales':
                st.caption('Contacto: primeros 45m desde entrada. Defensa/ruptura: primer toque de barrera a 0,5 ATR exterior a la banda en los 15m siguientes, excluyendo vela de contacto. Ambos en la misma vela: ambiguo. Sin contacto, gaps y desconocidos separados. Comparación desplazada 0,5 ATR hacia afuera: control imperfecto, no iguala distancia; comparar estratos y pares. Sin inferencia confirmatoria.')
                c=filtered(cov);st.dataframe(c.groupby(['method','level_tf','status']).agg(n=('op_id','size'),con_nivel=('nearest_count',lambda v:int(v.gt(0).sum())),con_soporte=('support_found','sum'),con_resistencia=('resistance_found','sum'),dentro=('inside_found','sum')).reset_index(),use_container_width=True)
            for name in names[mode]:
                d=filtered(read(name));st.write(name)
                if 'level_tf' in d:
                    tf=st.selectbox('TF de nivel', ['Todos',*sorted(d.level_tf.unique())],key='c61_'+name)
                    if tf!='Todos':d=d[d.level_tf.eq(tf)]
                st.dataframe(d.round(4),use_container_width=True);st.download_button('Descargar '+name,d.to_csv(index=False).encode(),name,key='c61_download_'+name)
        except (ValueError,OSError,KeyError) as exc:st.error(str(exc))
        return
    c=st.columns(3);decision=c[0].selectbox('Decisión',['Todas','Ejecutada','Omitidas','Sin cupo o saldo','Símbolo ocupado']);symbol=c[1].selectbox('Símbolo',['Todos',*sorted(q.symbol.unique())]);sort=c[2].selectbox('Orden',['entry_ms','neto_pct','simultaneous','aporte_neto'])
    if decision=='Omitidas':q=q[q.decision.ne('Ejecutada')]
    elif decision!='Todas':q=q[q.decision.eq(decision)]
    if symbol!='Todos':q=q[q.symbol.eq(symbol)]
    result=st.selectbox('Resultado neto',['Todos','Positivos','Negativos','Neutros'])
    if result!='Todos':q=q[q.neto_pct.gt(0) if result=='Positivos' else q.neto_pct.lt(0) if result=='Negativos' else q.neto_pct.eq(0)]
    if q.empty:st.info('Sin oportunidades con estos filtros.');return
    q=q.sort_values([sort,'op_id'],ascending=[sort=='entry_ms',True]);show=q[['op_id','symbol','periodo','entry_ms','decision','resultado','neto_pct','simultaneous','aporte_neto']].copy();show['UTC']=pd.to_datetime(show.entry_ms,unit='ms',utc=True);st.dataframe(show.drop(columns='entry_ms'),use_container_width=True)
    st.download_button('Descargar oportunidades filtradas',q.to_csv(index=False).encode(),'c61_oportunidades.csv')
    indexed=q.set_index('op_id',drop=False);op=st.selectbox('Seleccionar operación',q.op_id.tolist(),format_func=lambda n:f"#{n} | {indexed.loc[n,'symbol']} | {pd.to_datetime(indexed.loc[n,'entry_ms'],unit='ms',utc=True)} | {indexed.loc[n,'decision']} | {indexed.loc[n,'neto_pct']:+.3f}%")
    row=indexed.loc[op];lv=z[z.op_id.eq(op)].copy();room=read('room.csv.gz');st.dataframe(room[room.op_id.eq(op)][['method','level_tf','status','nearest_count','room_fav_pct','room_adv_pct']].round(4),use_container_width=True)
    c=st.columns(3);tf=c[0].selectbox('Velas del gráfico',[1,3,5,15,30,60,120],index=[1,3,5,15,30,60,120].index(int(row.tf)));pre_minutes=c[1].selectbox('Minutos PRE',[60,180,360,720,1440,2880],index=2);post_minutes=c[2].selectbox('Minutos POST',[60,120,180,360],index=1)
    show_post=st.checkbox('Mostrar POST en el gráfico',True);methods=st.multiselect('Métodos',['INDEPENDENT','HLL_NATIVE','INDEPENDENT_SHIFT','HLL_NATIVE_SHIFT'],default=['INDEPENDENT','HLL_NATIVE']);tfs=st.multiselect('TF horizontales',[3,5,15,30,60,120],default=[15,30,60]);roles=st.multiselect('Rol',['SUPPORT','RESISTANCE','INSIDE'],default=['SUPPORT','RESISTANCE','INSIDE']);limit=st.slider('Distancia máxima al precio (%)',.25,20.,5.,.25)
    lv=lv[lv.method.isin(methods)&lv.level_tf.isin(tfs)&lv.role.isin(roles)&lv.distance_pct.le(limit)]
    try:
        dataset=Path(m['dataset']);dp=json.loads((dataset/'plan.json').read_text())
        if sha(dataset/'plan.json')!=m['dataset_plan_sha256']:raise ValueError('Dataset plan mismatch')
        grid,meta=load_symbol(dataset,dp,row.symbol)
        if meta['sha256']!=m['source_hashes'][row.symbol]:raise ValueError('Dataset hash mismatch')
        st.plotly_chart(make_chart(grid,dp['origin_ms'],row,lv,tf,pre_minutes,post_minutes,show_post),use_container_width=True)
        st.caption('Verde: soporte geométrico; rojo: resistencia geométrica; sólido: independiente; rayado: HLL nativo; punteado: control desplazado. Bandas congeladas a la señal, prolongadas visualmente para medir su reacción; no implica que sigan activas posteriormente. Marcas de salida de omitidas son hipotéticas. Velas UTC; RSI Wilder reconstruido. Ampliar el gráfico más de 60m no modifica el protocolo estadístico ni la operación. Sin CVD intravela en esta vista; los gráficos anteriores permanecen intactos.')
        cols=['method','level_tf','role','origin','level_id','known_ms','pivot1_ms','pivot2_ms','low','high','distance_pct','distance_atr']+(['response','touch_ms','reaction_ms'] if show_post else [])
        table=lv[cols].copy()
        for f in ['known_ms','pivot1_ms','pivot2_ms','touch_ms','reaction_ms']:
            if f in table:table[f]=pd.to_datetime(table[f],unit='ms',utc=True)
        st.dataframe(table,use_container_width=True)
        with st.expander('Características PRE registradas'):
            st.dataframe(pre[pre.op_id.eq(op)].T.rename(columns={pre[pre.op_id.eq(op)].index[0]:'valor'}),use_container_width=True)
    except (ValueError,OSError,KeyError) as exc:st.error(str(exc))
