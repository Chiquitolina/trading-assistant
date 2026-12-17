"""Standalone reference-pilot view embedded in Universal Quant Features."""
import json
from pathlib import Path
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data.quant_features_lux_horizontal_v1 import VERSION,REFS,sha,ms,utc,compare,STEP

def chart(b,q,cut,ref,days=4,post=False,top=5):
    d=b[b.close_ms.between(cut-days*48*STEP,cut+(48*STEP if post else 0))];x=utc(d.close_ms)
    fig=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.8,.2],vertical_spacing=.035)
    fig.add_trace(go.Candlestick(x=x,open=d.open,high=d.high,low=d.low,close=d.close,name='Precio 30m'),row=1,col=1)
    fig.add_trace(go.Bar(x=x,y=d.quote_volume,name='Volumen quote'),row=2,col=1)
    # Dotted historical guide, not a claim of availability before the snapshot.
    for r in q.sort_values('rank').head(top).itertuples():
        start=max(int(d.close_ms.min()),int(r.first_anchor_ms));end=int(d.close_ms.max())
        fig.add_trace(go.Scatter(x=[utc(start),utc(end)],y=[r.center]*2,mode='lines',line=dict(dash='dot',width=1.5),name=f'{r.rank} · {r.family}',hovertemplate=f'{r.center:.8g}<extra></extra>'),row=1,col=1)
        anchors=json.loads(r.anchor_times);a=b[b.close_ms.isin(anchors)&b.close_ms.ge(start)&b.close_ms.le(cut)]
        fig.add_trace(go.Scatter(x=utc(a.close_ms),y=a.low if r.family=='LOST_SUPPORT_RECLAIM' else a.high,mode='markers',marker=dict(size=6),showlegend=False),row=1,col=1)
    if ref>0:fig.add_hline(y=ref,line_color='#ea5555',line_width=2,row=1,col=1,annotation_text='Referencia manual (no participa del detector)')
    fig.add_vline(x=utc(cut),line_color='#e5bc5c',line_dash='dash',row='all',col=1)
    fig.update_layout(height=720,xaxis_rangeslider_visible=False,legend=dict(orientation='h'),margin=dict(l=10,r=10,t=30,b=10));return fig

def render_lux(st,root):
    version=st.radio("Versión Horizontal Reference", ["V1 original", "V2 memoria", "V3 activación", "V3.1 comportamiento", "V3.3 ejecución", "SHORT V1 pérdidas", "V3.4 Multi-Period", "V3.4B · Estrategias y cartera", "VIVO · Radar horizontal 30m", "VIVO V1.1 · Radar de situaciones", "VIVO V1.2 · Order Flow Bubbles", "LUX Micro · BTC 5m"], horizontal=True, index=1)
    if version=="LUX Micro · BTC 5m":
        from dashboard.views.quant_features_lux_micro_atlas_view import render_lux_micro_atlas
        render_lux_micro_atlas(st,root);return
    if version=="VIVO V1.2 · Order Flow Bubbles":
        from dashboard.views.quant_features_lux_horizontal_live_v12_view import render_lux_live_v12
        render_lux_live_v12(st,root);return
    if version=="VIVO V1.1 · Radar de situaciones":
        from dashboard.views.quant_features_lux_horizontal_live_v11_view import render_lux_live_v11
        render_lux_live_v11(st,root);return
    if version=="VIVO · Radar horizontal 30m":
        from dashboard.views.quant_features_lux_horizontal_live_v1_view import render_lux_live
        render_lux_live(st,root);return
    if version=="V3.4B · Estrategias y cartera":
        from dashboard.views.quant_features_lux_horizontal_v34b_view import render_lux_v34b
        render_lux_v34b(st,root);return
    if version=="V3.4 Multi-Period":
        from dashboard.views.quant_features_lux_horizontal_v34_view import render_lux_v34
        render_lux_v34(st,root);return
    if version=="SHORT V1 pérdidas":
        from dashboard.views.quant_features_lux_short_v1_view import render_short
        render_short(st,root);return
    if version=="V3.3 ejecución":
        from dashboard.views.quant_features_lux_horizontal_v33_view import render_lux_v33
        render_lux_v33(st,root);return
    if version=="V3.1 comportamiento":
        from dashboard.views.quant_features_lux_horizontal_v31_view import render_lux_v31
        render_lux_v31(st,root);return
    if version=="V3 activación":
        from dashboard.views.quant_features_lux_horizontal_v3_view import render_lux_v3
        render_lux_v3(st,root);return
    if version=="V2 memoria":
        from dashboard.views.quant_features_lux_horizontal_v2_view import render_lux_v2
        render_lux_v2(st,root);return
    st.subheader('Horizontal Reference Lab · LUX V1 (independiente)')
    st.caption('Réplica de hipótesis visuales, no algoritmo de Lux. Niveles generados sin referencia manual, usando sólo velas cerradas. UTC. No es un backtest de rentabilidad.')
    runs=[]
    for p in sorted(Path(root).parent.iterdir()):
        try:m=json.loads((p/'summary.json').read_text())
        except (OSError,ValueError):continue
        if m.get('version')==VERSION and m.get('phase') in ('COMPLETE','PARTIAL'):runs.append(p)
    if not runs:st.info('Ejecutá el motor offline quant_features_lux_horizontal_v1 para descargar el piloto de diciembre.');return
    p=st.selectbox('Corrida LUX',runs,format_func=lambda p:p.name);m=json.loads((p/'summary.json').read_text());st.json(m['symbols'],expanded=False)
    if m['errors']:st.warning(str(m['errors']))
    s=st.selectbox('Símbolo LUX',list(m['symbols']));ref0,t0=REFS[s]
    if s=="CTRUSDT":ref0=.0158
    @st.cache_data(show_spinner=False)
    def read(path,digest):
        if sha(path)!=digest:raise ValueError('Hash mismatch '+str(path))
        return pd.read_csv(path)
    def get(n):name=f'{s}_{n}.csv.gz';return read(p/name,m['hashes'][name])
    try:b,l,br=get('bars'),get('levels'),get('breaks')
    except (ValueError,OSError,KeyError) as e:st.error(str(e));return
    stamps=b.close_ms.astype(int).tolist();target=ms(t0);idx=min(range(len(stamps)),key=lambda i:abs(stamps[i]-target))
    st.caption('Fecha inicial estimada de la captura; confirmar hora exacta y zona horaria. TRADOOR se estimó desde duración y hora de TP. CTR usa precio aproximado.')
    cut=st.select_slider('Cierre PRE de referencia (UTC)',options=stamps,value=stamps[idx],format_func=lambda t:str(utc(t)),key=f'luxcut_{s}')
    ref=st.number_input('Precio de línea roja (editable)',min_value=0.00000001,value=float(ref0),format='%.8f',step=.00000001,key=f'luxref_{s}')
    c=st.columns(3);days=c[0].selectbox('Días PRE',[2,4,7,15],index=1);top=c[1].selectbox('Candidatos por ranking PRE',[1,3,5,10,30,100],index=2);post=c[2].checkbox('Mostrar POST 24h (sólo visual)',False)
    q=compare(l,cut,ref);show=q.sort_values('rank').head(top)
    if not q.empty:
        best=q.iloc[0];st.write(f"Más próximo a referencia: {best.center:.8g} · error {best.error_pct:.3f}% · ranking PRE {int(best['rank'])} · {'dentro de banda' if best.in_band else 'fuera de banda'}")
        st.caption('La cercanía a la referencia es sólo diagnóstico. No se utiliza para ordenar los candidatos del gráfico por defecto.')
    else:st.info('Sin candidatos en este cierre (puede faltar warmup o niveles dentro del rango de búsqueda).')
    focus=st.checkbox('Mostrar también candidato más próximo a referencia (diagnóstico)',False)
    if focus and not q.empty and best['rank'] not in show['rank'].values:
        show=pd.concat([show,q.head(1)]);show=show.sort_values('rank')
    st.plotly_chart(chart(b,show,cut,ref,days,post,len(show)),use_container_width=True)
    st.caption('Líneas punteadas: geometría reconstruida al cierre seleccionado, extendida hacia los anclajes sólo como guía visual. No significa que el nivel existiera entonces. Los puntos son los pivotes o máximos de origen. El rompimiento se evalúa usando el snapshot del cierre anterior.')
    st.dataframe(q,use_container_width=True);st.download_button('Descargar candidatos del cierre',q.to_csv(index=False).encode(),f'{s}_reference.csv')
    if post:
        st.write('Rupturas de cierre registradas (múltiples familias pueden compartir un evento)');st.dataframe(br.assign(signal_utc=utc(br.signal_ms)),use_container_width=True)
    st.download_button('Descargar todos los candidatos',l.to_csv(index=False).encode(),f'{s}_levels.csv')
