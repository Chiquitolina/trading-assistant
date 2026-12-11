"""On-demand minute diagnostics for the existing divergence inspector."""
import json
from pathlib import Path
import pandas as pd
from engine.live.data import quant_features_cvd_volume_v168c3 as core


def load_case(root,parent_name,symbol,close_ms,post,signature):
    # Signature participates in Streamlit cache invalidation; source verifies bytes on rebuild.
    m,plan,p,s=core.source(root,parent_name);g,origin=core.load_grid(m,s,symbol)
    end=min(int(m['end_ms']),int(s['development_end_ms'] if close_ms<=s['development_end_ms'] else s['end_ms']))
    f=core.read_flow(m,plan,symbol,g,origin,close_ms-140*core.STEP,min(end,close_ms+post*core.STEP))
    return f,end


def fingerprint(root,parent,symbol,close,post):
    from engine.live.data.quant_features_orderflow_v15 import requested_days
    from engine.live.data.quant_features_footprint_v13 import paths as archive_paths
    root=Path(root);m=json.loads((root/'summary.json').read_text());ds=Path(m['dataset'])
    paths=[Path(core.__file__),root/'summary.json',root/'plan.json',Path(parent)/'summary.json',ds/'plan.json',ds/(symbol+'.npz'),ds/(symbol+'.json')]
    sig=tuple((str(p),p.stat().st_size,p.stat().st_mtime_ns,p.stat().st_ctime_ns) for p in paths)
    days=requested_days(max(close-140*core.STEP,m['start_ms']+core.STEP),min(close+post*core.STEP,m['end_ms']),1)
    raw=[p for d in days for p in archive_paths(m['root'],symbol,d)]
    return sig+tuple((str(p),p.stat().st_size,p.stat().st_mtime_ns,p.stat().st_ctime_ns) if p.is_file() else (str(p),0,0,0) for p in raw)


def render(root,run,row,key):
    import streamlit as st
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots
    st.caption('C.3 · AggTrades 1m reconciliados V1.5.1; el gráfico usa Delta por minuto, no correlación con el nivel acumulado de CVD.')
    if int(row['tf'])!=1:
        st.info('Primera implementación limitada a divergencias de 1m.');return
    if not st.checkbox('Calcular dinámica CVD–Volumen de esta divergencia',key=key+'_cvv_load'):
        st.caption('Lectura local bajo demanda. No descarga datos ni requiere nueva corrida.');return
    show=st.checkbox('Mostrar confirmaciones posteriores (POST)',False,key=key+'_cvv_post');post=15 if show else 0
    try:
        sym=str(row['symbol']);close=int(row['close_ms']);sig=fingerprint(root,run,sym,close,post)
        cached=st.cache_data(max_entries=4,show_spinner='Reconstruyendo AggTrades locales de 1m...')(load_case)
        f,end=cached(str(root),Path(run).name,sym,close,post,sig)
        snap,events=core.inspect_case(row,f,post,end)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        st.warning('Dinámica no disponible: '+str(exc));return
    def fmt(k,suffix=''):
        v=snap.get('cvv_'+k)
        return 'Sin dato' if pd.isna(v) else f'{float(v):.2f}{suffix}'
    cols=st.columns(4)
    for col,label,k,suffix in zip(cols,['Volumen / ref. 20','Delta %','Compras agresivas','Delta / ref. 20'],['volume_rel20','delta_pct','buy_pct','delta_rel20'],['x',' %',' %','x']):col.metric(label,fmt(k,suffix))
    c=st.columns(3);c[0].metric('Corr. Delta–Vol. 24',fmt('corr_volume_delta_24'));c[1].metric('Corr. |Delta|–Vol. 24',fmt('corr_volume_abs_delta_24'));c[2].metric('Último pico favorable (velas)',fmt('last_buy_spike_lag' if row['direction']=='LONG' else 'last_sell_spike_lag'))
    st.caption('Correlación Pearson firmada y absoluta; los períodos sin cobertura y varianza cero quedan sin dato. La referencia de volumen excluye la vela actual.')
    w=f[f.close_ms.ge(close-60*core.STEP)].copy();x=pd.to_datetime(w.close_ms,unit='ms',utc=True)
    fig=make_subplots(rows=5,cols=1,shared_xaxes=True,row_heights=[.30,.18,.18,.17,.17],vertical_spacing=.045,subplot_titles=['Precio 1m','Volumen relativo 20 (color según Delta)','CVD por segmento (USDT)','Delta %','Delta / volumen de referencia'])
    fig.add_trace(go.Candlestick(x=x,open=w.price_open,high=w.price_high,low=w.price_low,close=w.price_close,name='Precio'),row=1,col=1)
    colors=['#77808c' if pd.isna(v) else '#54b98c' if v>=0 else '#d77575' for v in w.delta_quote]
    fig.add_trace(go.Bar(x=x,y=w.volume_rel20,marker_color=colors,name='Volumen/ref.'),row=2,col=1)
    fig.add_trace(go.Scatter(x=x,y=w.cvd_segment_quote,mode='lines',connectgaps=False,name='CVD',line=dict(color='#7ab8ac')),row=3,col=1)
    fig.add_trace(go.Bar(x=x,y=w.delta_pct,marker_color=colors,name='Delta %'),row=4,col=1)
    fig.add_trace(go.Bar(x=x,y=w.delta_rel20,marker_color=colors,name='Delta/ref.'),row=5,col=1)
    fig.add_hline(y=2,line_dash='dot',row=2,col=1)
    fig.add_hline(y=20,line_dash='dot',row=4,col=1);fig.add_hline(y=-20,line_dash='dot',row=4,col=1)
    fig.add_vline(x=pd.to_datetime(close,unit='ms',utc=True),line_dash='dash',line_color='#e6ad55')
    if show:
        for e in events[1:]:
            if e['status']=='TRIGGERED':fig.add_vline(x=pd.to_datetime(e['trigger_ms'],unit='ms',utc=True),line_dash='dot',line_color='#7ab8ac')
    fig.update_layout(height=780,showlegend=False,xaxis_rangeslider_visible=False,template='plotly_dark',margin=dict(l=20,r=20,t=40,b=20));st.plotly_chart(fig,use_container_width=True)
    st.dataframe(pd.DataFrame([{'Ventana':n,'Delta %':fmt(f'delta_pct_{n}',' %'),'Delta USDT':fmt(f'delta_sum_{n}'),'Corr. Vol–Delta':fmt(f'corr_volume_delta_{n}'),'Corr. Vol–|Delta|':fmt(f'corr_volume_abs_delta_{n}')} for n in core.WINDOWS]),hide_index=True,use_container_width=True)
    st.dataframe(pd.DataFrame([{'Variable':label,'Valor PRE':fmt(k)} for label,k in [('Aceleración de Delta normalizado','delta_accel_ref'),('Retorno / magnitud de Delta normalizado','price_per_abs_delta_ref'),('Delta → precio lag 1 (24 pares)','corr_delta_leads_price_1_24'),('Delta → precio lag 3 (24 pares)','corr_delta_leads_price_3_24'),('Volumen → Delta lag 1 (24 pares)','corr_volume_leads_delta_1_24'),('Volumen → Delta lag 3 (24 pares)','corr_volume_leads_delta_3_24'),('Minutos desde pico comprador','last_buy_spike_lag'),('Minutos desde pico vendedor','last_sell_spike_lag')]]),hide_index=True,use_container_width=True)
    st.caption('Proxies: iniciativa = pico con avance favorable > 0,25 del rango medio previo; absorción posible = pico con avance ≤ 0,25 del rango. No mide órdenes pasivas ni demuestra absorción.')
    st.dataframe(pd.DataFrame([{'Mecanismo':k,'Estado PRE':('Sin dato' if pd.isna(snap.get('cvv_'+k)) else 'Sí' if bool(snap['cvv_'+k]) else 'No')} for k in ('initiative_buy','initiative_sell','absorption_proxy_buy','absorption_proxy_sell','flip_sell_to_buy','flip_buy_to_sell')]),hide_index=True,use_container_width=True)
    if show:
        st.caption('POST: entradas alternativas, no filtros retroactivos. Rupturas E4/E5 son rangos de 10 velas, no líneas estructurales HLL.')
        ev=pd.DataFrame(events)[['policy','status','trigger_ms','policy_entry_ms','lag_min']]
        for k in ('trigger_ms','policy_entry_ms'):ev[k]=pd.to_datetime(ev[k],unit='ms',utc=True)
        st.dataframe(ev,hide_index=True,use_container_width=True)
    st.download_button('Exportar dinámica visible',w[['close_ms','valid','volume_quote','delta_quote','volume_rel20','delta_pct','delta_rel20','buy_pct']].to_csv(index=False).encode(),'cvd_volume_1m.csv',key=key+'_cvv_export')
