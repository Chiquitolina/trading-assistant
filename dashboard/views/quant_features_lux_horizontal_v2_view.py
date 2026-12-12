"""Causal memory inspection. Manual reference is used only for diagnostic comparison."""
import json
from pathlib import Path
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data.quant_features_lux_horizontal_v2 import VERSION,REFS,STEP,sha,ms,utc,memory_at,compare

def chart(b,q,cut,ref,days=4,post=False):
    d=b[b.close_ms.between(cut-days*48*STEP,cut+(48*STEP if post else 0))]
    fig=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.8,.2],vertical_spacing=.035)
    fig.add_trace(go.Candlestick(x=utc(d.close_ms),open=d.open,high=d.high,low=d.low,close=d.close,name='Precio 30m'),row=1,col=1)
    fig.add_trace(go.Bar(x=utc(d.close_ms),y=d.quote_volume,name='Volumen quote'),row=2,col=1)
    for r in q.itertuples():
        start=max(int(d.close_ms.min()),int(r.first_seen_ms));end=cut
        if start>end:continue
        fig.add_trace(go.Scatter(x=[utc(start),utc(end)],y=[r.center]*2,mode='lines',line=dict(width=1.5,dash='solid' if r.current else 'dot'),name=f'{r.rank} · {r.center:.8g}',hovertemplate=f'{r.families}<extra></extra>'),row=1,col=1)
    fig.add_hline(y=ref,line_color='#ea5555',line_width=2,row=1,col=1,annotation_text='Referencia manual, sólo diagnóstico')
    fig.add_vline(x=utc(cut),line_color='#e5bc5c',line_dash='dash',row='all',col=1)
    fig.update_layout(height=700,xaxis_rangeslider_visible=False,legend=dict(orientation='h'));return fig

def render_lux_v2(st,root):
    st.subheader('Horizontal Reference Lab · LUX V2 — Memoria y activación')
    st.caption('Hipótesis ajustada tras observar cuatro casos de referencia. No es validación independiente ni algoritmo de Lux. Niveles agrupados por centro idéntico; no fusiona precios vecinos. La referencia no participa en detección ni ranking.')
    runs=[]
    for p in sorted(Path(root).parent.iterdir()):
        try:m=json.loads((p/'summary.json').read_text())
        except (OSError,ValueError):continue
        if m.get('version')==VERSION and m.get('phase')=='COMPLETE':runs.append(p)
    if not runs:st.info('Ejecutá quant_features_lux_horizontal_v2 sobre la corrida V1 existente.');return
    p=st.selectbox('Corrida V2',runs,format_func=lambda p:p.name);m=json.loads((p/'summary.json').read_text());s=st.selectbox('Símbolo V2',list(m['symbols']));ref0,t0=REFS[s]
    @st.cache_data(show_spinner=False)
    def read(path,digest):
        if sha(path)!=digest:raise ValueError('Hash mismatch '+str(path))
        return pd.read_csv(path)
    def get(n):name=f'{s}_{n}.csv.gz';return read(p/name,m['hashes'][name])
    try:b,d,k=get('bars'),get('detections'),get('activations')
    except (ValueError,OSError,KeyError) as e:st.error(str(e));return
    stamps=b.close_ms.astype(int).tolist();target=ms(t0);idx=min(range(len(stamps)),key=lambda i:abs(stamps[i]-target))
    cut=st.select_slider('Cierre PRE V2 UTC',options=stamps,value=stamps[idx],format_func=lambda t:str(utc(t)),key=f'luxv2cut_{s}')
    ref=st.number_input('Precio referencia manual V2',min_value=.00000001,value=float(ref0),format='%.8f',step=.00000001,key=f'luxv2ref_{s}')
    @st.cache_data(show_spinner=False)
    def at(d,b,cut):return memory_at(d,b,cut)
    q=compare(at(d,b,cut),ref);c=st.columns(3);c[0].metric('Niveles en memoria',len(q));c[1].metric('Dentro del filtro V1',int(q.near.sum()));c[2].metric('Coincidencias manuales',int(q.in_band.sum()))
    if not q.empty:
        best=q.iloc[0];st.write(f"Más próximo: {best.center:.8g} · error {best.error_pct:.3f}% · ranking global {int(best['rank'])} · {'dentro' if best.in_band else 'fuera'} de banda · {best.families}")
    f=st.radio('Universo gráfico',['Cercanos (filtro V1)','Todos en memoria','Detectados en este cierre'],horizontal=True)
    subset=q[q.near] if f=='Cercanos (filtro V1)' else q[q.current] if f=='Detectados en este cierre' else q
    c=st.columns(3);top=c[0].selectbox('Top por proximidad global',[5,10,15,30,100]);days=c[1].selectbox('Días PRE V2',[2,4,7,15],index=1);post=c[2].checkbox('Mostrar POST 24h V2 (sólo gráfico)',False)
    show=subset.sort_values('rank').head(top)
    if st.checkbox('Añadir candidato más próximo a referencia (diagnóstico V2)',False) and not q.empty:show=pd.concat([show,q.head(1)]).drop_duplicates('memory_id')
    st.plotly_chart(chart(b,show,cut,ref,days,post),use_container_width=True)
    st.caption('Líneas desde primera detección hasta corte; no implica que estuvieron visibles todo el tiempo en V1. Sólida: detectado al corte. Punteada: memoria. TTL de 168h desde última detección; se reinicia ante huecos. No se prolongan niveles en POST.')
    st.dataframe(q.assign(first_utc=utc(q.first_seen_ms),last_utc=utc(q.last_seen_ms)),use_container_width=True)
    st.download_button('Descargar memoria al corte',q.to_csv(index=False).encode(),f'{s}_memory.csv')
    if post:
        a=k[k.signal_ms.between(cut+STEP,cut+48*STEP)].copy();a['in_band']=a.low.le(ref)&a.high.ge(ref);st.write('Activaciones POST (no son operaciones independientes)');st.dataframe(a.assign(signal_utc=utc(a.signal_ms)),use_container_width=True)
    st.download_button('Descargar activaciones V2',k.to_csv(index=False).encode(),f'{s}_activations.csv')
