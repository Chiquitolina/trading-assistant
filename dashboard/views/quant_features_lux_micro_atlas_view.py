"""LUX Micro in the existing 8512 research laboratory."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from engine.live.data import quant_features_lux_micro_atlas as a
from engine.live.data import quant_features_lux_micro_v1 as v

BUY="#38c29a"
SELL="#ea7180"
FOCUS="#e7bb65"
MUTED="#97a5bc"


def utc(x):
    return pd.to_datetime(x,unit="ms",utc=True)


def money(x):
    if not np.isfinite(x):return "—"
    return f"{x/1e6:,.2f}M USDT"


def ratio(x):
    return f"{x:.2f}×" if np.isfinite(x) else "—"


def segment_cvd(f,step):
    x=f.sort_values("close_ms").copy()
    x["delta_quote"]=pd.to_numeric(x.delta_quote,errors="coerce").astype(float)
    valid=x.valid.eq(True)&x.delta_quote.notna()
    split=(x.close_ms.diff()!=step)|(~valid.shift(fill_value=False))|(~valid)
    x["segment"]=split.cumsum()
    x["cvd"]=x.delta_quote.where(valid).groupby(x.segment).cumsum()
    return x


def price_chart(b, cut, focus, maps, pre_hours, post_minutes, intervals=None, anchors=None):
    lo=cut-pre_hours*60*v.MIN;hi=cut+post_minutes*v.MIN
    g=b[b.close_ms.between(lo+a.STEP,hi)]
    fig=go.Figure(go.Candlestick(x=utc(g.close_ms-a.STEP//2),open=g.open,high=g.high,low=g.low,close=g.close,
        increasing_line_color=BUY,decreasing_line_color=SELL,name="Velas 5m"))
    if intervals is not None and anchors is not None:
        from dashboard.views.quant_features_lux_micro_structure_v12_view import lifecycle
        lifecycle(fig,g,lo,cut,hi,focus,maps,intervals,anchors)
    else:
        # Only PRE snapshot geometry. Draw from availability for this snapshot, not arbitrary historical anchor.
        m=maps[maps.cut_ms.eq(cut)].drop_duplicates("level_id")
        for r in m.itertuples():
            if r.level_id==focus["level_id"]:continue
            if r.center<g.low.min()*.995 or r.center>g.high.max()*1.005:continue
            color=SELL if r.side==1 else BUY
            fig.add_shape(type="line",x0=utc(r.map_available_ms),x1=utc(hi),y0=r.center,y1=r.center,line=dict(color=color,dash="dot",width=1.4))
            fig.add_annotation(x=utc(hi),y=r.center,text=f"{r.center:,.1f}",showarrow=False,xanchor="right",yshift=6,font=dict(color=color,size=10))
        known=max(lo,int(focus.get("break_ms",cut))-a.STEP) if "break_ms" in focus else cut-a.STEP
        fig.add_shape(type="rect",x0=utc(known),x1=utc(hi),y0=focus["low"],y1=focus["high"],
                      line=dict(color=FOCUS,width=1),fillcolor="rgba(231,187,101,.12)",layer="below")
        fig.add_annotation(x=utc(hi),y=focus["center"],text=f"Foco {focus['center']:,.1f}",showarrow=False,xanchor="right",font=dict(color=FOCUS,size=11))
    fig.add_shape(type="line",x0=utc(cut),x1=utc(cut),y0=0,y1=1,yref="paper",line=dict(color=FOCUS,dash="dash",width=1))
    if post_minutes:
        fig.add_vrect(x0=utc(cut),x1=utc(hi),fillcolor=MUTED,opacity=.08,line_width=0)
    fig.update_layout(height=520,template="plotly_dark",xaxis_rangeslider_visible=False,showlegend=False,
        margin=dict(l=10,r=10,t=10,b=15),yaxis=dict(side="right",fixedrange=False),
        xaxis=dict(range=[utc(lo),utc(hi)]),hovermode="x unified")
    return fig


def detail_chart(b,flow,cells,cut,focus,minutes,post,flow_step,min_quote,max_bubbles):
    lo=cut-minutes*v.MIN;hi=cut+post*v.MIN
    p=b[b.close_ms.between(lo+v.MIN,hi)]
    f=segment_cvd(flow[(flow.close_ms>lo)&(flow.close_ms<=hi)],flow_step)
    fig=make_subplots(rows=3,cols=1,shared_xaxes=True,row_heights=[.69,.16,.15],vertical_spacing=.045)
    fig.add_trace(go.Candlestick(x=utc(p.close_ms-v.MIN//2),open=p.open,high=p.high,low=p.low,close=p.close,
            increasing_line_color=BUY,decreasing_line_color=SELL,name="Velas 1m"),row=1,col=1)
    ylo=float(p.low.min());yhi=float(p.high.max())
    pad=max((yhi-ylo)*.08,float(p.close.iloc[-1])*.00015)
    fig.update_yaxes(range=[ylo-pad,yhi+pad],side="right",row=1,col=1)
    fig.add_shape(type="rect",x0=utc(lo),x1=utc(hi),y0=focus["low"],y1=focus["high"],
        fillcolor="rgba(231,187,101,.09)",line=dict(color=FOCUS,width=1,dash="dot"),row=1,col=1)
    # Cells are 5s × 1bp × side, not individual raw trades. Use only complete, reconciled minutes.
    if not cells.empty:
        q=cells[cells.valid.eq(True)&cells.time_ms.between(lo,hi-1)&(cells.quote>=min_quote)]
        q=q.nlargest(max_bubbles,"quote")
        sizeref=max(float(q.quote.max()),1)*2/28**2 if len(q) else 1
        for side,color in (("BUY",BUY),("SELL",SELL)):
            z=q[q.side.eq(side)]
            if z.empty:continue
            fig.add_trace(go.Scatter(x=utc(z.time_ms+2500),y=z.vwap,mode="markers",name="Compra" if side=="BUY" else "Venta",
                marker=dict(color=color,size=z.quote,sizemode="area",sizeref=sizeref,sizemin=3,opacity=.65,line=dict(width=.5,color=color)),
                customdata=np.column_stack([z.quote,z.records,z.max_trade]),
                hovertemplate="%{y:,.1f}<br>Notional %{customdata[0]:,.0f} USDT<br>aggTrades %{customdata[1]:,.0f}<br>Mayor agregado %{customdata[2]:,.0f}<extra></extra>"),row=1,col=1)
    if not f.empty:
        fig.add_trace(go.Bar(x=utc(f.close_ms-flow_step//2),y=f.delta_quote,
              marker_color=np.where(f.delta_quote>=0,BUY,SELL),name=f"Delta {flow_step//v.MIN}m",width=flow_step*.88),row=2,col=1)
        for i,(_,z) in enumerate(f[f.cvd.notna()].groupby("segment")):
            fig.add_trace(go.Scatter(x=utc(z.close_ms-flow_step//2),y=z.cvd,mode="lines+markers",marker=dict(size=3),line=dict(color="#b3a5ff",width=1.6),
                 connectgaps=False,name="CVD por tramo",showlegend=i==0),row=3,col=1)
    for row in range(1,4):
        fig.add_shape(type="line",x0=utc(cut),x1=utc(cut),y0=0,y1=1,yref=f"y{row if row>1 else ''} domain",
                    xref=f"x{row if row>1 else ''}",line=dict(color=FOCUS,dash="dash",width=1))
        fig.update_xaxes(range=[utc(lo),utc(hi)],row=row,col=1)
    fig.update_yaxes(title_text="Delta",side="right",row=2,col=1)
    fig.update_yaxes(title_text="CVD",side="right",row=3,col=1)
    fig.update_layout(height=520,template="plotly_dark",xaxis_rangeslider_visible=False,
        margin=dict(l=10,r=10,t=10,b=15),legend=dict(orientation="h",y=1.07,x=0),hovermode="closest")
    return fig


def load_new(root,day,meta,read):
    ff=[];mm=[];cc=[]
    for d in (-1,0,1):
        date=(pd.Timestamp(day)+pd.Timedelta(days=d)).strftime("%Y-%m-%d")
        base=root/"agg_days"/date
        try:manifest=json.loads((base/"manifest.json").read_text())
        except FileNotFoundError:continue
        if manifest["price_sha256"]!=meta["hashes"]["bars_1m.csv.gz"]:
            raise ValueError("New flow price parent mismatch")
        for name,dest in (("flow5.csv.gz",ff),("flow1.csv.gz",mm),("cells.csv.gz",cc)):
            dest.append(read(str(base/name),manifest["hashes"][name]))
    def join(xs,cols):return pd.concat(xs,ignore_index=True) if xs else pd.DataFrame(columns=cols)
    return (join(ff,["close_ms","valid",*a.FLOW_FIELDS]),join(mm,["close_ms","valid",*a.FLOW_FIELDS]),
            join(cc,["time_ms","valid","quote","side","vwap","records","max_trade"]))


def render_lux_micro_atlas(st,root):
    folder=Path(root).parent/"lux_micro_atlas_btc"
    mode=st.radio("LUX Micro",["Atlas e inspección","Investigación · flujo y estructura","Calidad de horizontales","Secuencias Order Flow V1.3","Failed Break V1.4"],horizontal=True,key="micro11_mode")
    if mode=="Failed Break V1.4":
        from dashboard.views.quant_features_lux_micro_failed_break_v14_view import render_failed_break_v14
        render_failed_break_v14(st,folder)
        return
    if mode=="Secuencias Order Flow V1.3":
        from dashboard.views.quant_features_lux_micro_sequential_v13_view import render_seq13
        render_seq13(st,folder)
        return
    if mode=="Calidad de horizontales":
        from dashboard.views.quant_features_lux_micro_structure_v12_view import render_quality
        render_quality(st,folder)
        return
    if mode=="Investigación · flujo y estructura":
        from dashboard.views.quant_features_lux_micro_research_v11_view import render_micro_research_v11
        render_micro_research_v11(st,folder)
        return
    st.subheader("LUX Micro · BTCUSDT")
    st.caption("Estructuras nativas 5m · inspección 1m · Binance USD-M Futures. Investigación histórica, no señales de operación.")
    if not (folder/"atlas_manifest.json").exists():
        st.info("Extraé UQ_LUX_MICRO_ATLAS_BTC_DATOS.zip en la raíz del proyecto. El visor requiere reports/quant_features_v1/lux_micro_atlas_btc/atlas_manifest.json.")
        return
    @st.cache_data(show_spinner=False,max_entries=24)
    def read(path,digest):
        if v.sha(path)!=digest:raise ValueError("SHA mismatch "+path)
        return pd.read_csv(path)
    try:
        meta=json.loads((folder/"atlas_manifest.json").read_text())
        if meta["symbol"]!="BTCUSDT" or meta["version"]!="LUX_MICRO_ATLAS_V1":raise ValueError("Wrong atlas identity")
        def get(n):
            n=n+".csv.gz";return read(str(folder/n),meta["hashes"][n])
        b,b5,contacts,maps,retests,prior=[get(n) for n in ("bars_1m","bars_5m","contacts","maps","retests","prior_flow5")]
    except (OSError,ValueError,KeyError) as exc:st.error(str(exc));return
    intervals=anchors=quality=None
    try:
        from dashboard.views.quant_features_lux_micro_structure_v12_view import load_history,quality_panel
        intervals,anchors,quality=load_history(folder,read)
    except FileNotFoundError:
        st.info("Historial de vigencia aún no generado: se mantiene el mapa PRE original. Ejecutá quant_features_lux_micro_structure_v12.")
    except (OSError,ValueError,KeyError) as exc:
        st.warning("Historial estructural no disponible: "+str(exc))
    k=st.columns(4)
    k[0].metric("Velas de estudio 5m",f"{meta['study_bars_5m']:,}")
    k[1].metric("Contactos 5m",f"{meta['contacts']:,}")
    k[2].metric("Etapas de retest",f"{meta['retest_stages']:,}")
    k[3].metric("Flujo previo válido",f"{meta['prior_flow_valid']:,}/{meta['prior_flow_bars']:,}")
    st.caption("1 sep – 11 dic 2026 UTC. Contactos y etapas pueden solaparse; no son operaciones independientes.")
    controls=st.columns([1,1.35,1.3,1])
    day=controls[0].date_input("Día UTC",value=pd.Timestamp("2026-11-17").date(),
        min_value=pd.Timestamp(meta["start"]).date(),max_value=(pd.Timestamp(meta["end_exclusive"])-pd.Timedelta(days=1)).date(),key="micro_atlas_day")
    source=controls[1].selectbox("Fuente de flujo",["V151 STRICT previo (15–29 nov)","aggTrades nuevos / caché"],key="micro_atlas_source")
    kind=controls[2].selectbox("Situación",["Todos los contactos","Ruptura","Defensa","Barrida","Retest defendido","Confirmación retest","Posible absorción","Ruptura con agresión"],key="micro_atlas_kind")
    side=controls[3].selectbox("Lado",["Ambos","Superior","Inferior"],key="micro_atlas_side")
    lo=v.ms(str(day));hi=lo+1440*v.MIN
    try:
        if source.startswith("V151"):
            f5=prior;f1=pd.DataFrame(columns=["close_ms","valid",*a.FLOW_FIELDS]);cells=pd.DataFrame()
        else:f5,f1,cells=load_new(folder,day,meta,read)
        feature=a.flow_features(b5,f5)
        q=a.annotate(contacts[contacts.contact_ms.between(lo+1,hi)].copy(),feature)
    except (ValueError,OSError,KeyError) as exc:st.error(str(exc));return
    cov=feature[feature.close_ms.between(lo+1,hi)].valid.sum()
    st.progress(float(cov)/288,text=f"Flujo 5m válido del día: {cov}/288 velas")
    if source.startswith("V151"):
        with st.expander("Hallazgos del histórico de agresión · 15–29 nov"):
            zall=a.annotate(contacts,feature)
            candidates=zall[zall.absorption_candidate | zall.break_aggression].copy()
            st.write(f"{int(zall.absorption_candidate.sum())} contactos candidatos a absorción · {int(zall.break_aggression.sum())} rupturas con agresión · {int((zall.valid & zall.adverse_ratio.notna()).sum())} contactos con baseline evaluable. No son trades.")
            candidates["UTC"]=utc(candidates.contact_ms)
            st.dataframe(candidates[["UTC","flow_state","center","adverse_share","adverse_ratio","advance_atr"]],use_container_width=True,hide_index=True)
            st.caption("Seleccioná la fecha y situación arriba para inspeccionar un caso en ambos gráficos.")
    day_ret=retests[retests.signal_ms.between(lo+1,hi)].copy()
    if side!="Ambos":q=q[q.side.eq(1 if side=="Superior" else -1)];day_ret=day_ret[day_ret.break_direction.eq(1 if side=="Superior" else -1)]
    k=st.columns(4)
    k[0].metric("Rupturas",int(q.breakout.sum()))
    k[1].metric("Defensas",int(q.defense.sum()))
    k[2].metric("Barridas",int(q.sweep.sum()))
    k[3].metric("Absorción candidata",int(q.absorption_candidate.sum()) if cov else "—")
    if kind in ("Retest defendido","Confirmación retest"):
        choices=day_ret[day_ret.rule.eq("DEFEND" if kind=="Retest defendido" else "CONFIRM")].copy()
        choices["cut_ms"]=choices.signal_ms
        choices["label"]=choices.rule
        is_retest=True
    else:
        filters={"Ruptura":"breakout","Defensa":"defense","Barrida":"sweep","Posible absorción":"absorption_candidate","Ruptura con agresión":"break_aggression"}
        choices=q[q[filters[kind]]] if kind in filters else q
        choices=choices.copy();choices["cut_ms"]=choices.contact_ms
        choices["label"]=np.select([choices.absorption_candidate,choices.break_aggression,choices.sweep,choices.breakout,choices.defense],
            ["Absorción candidata","Ruptura + agresión","Barrida","Ruptura","Defensa"],default="Contacto")
        is_retest=False
    if choices.empty:
        st.info("No hay detecciones que cumplan este filtro en el día y fuente elegidos. La ausencia de flujo no cuenta como ausencia de absorción.")
        return
    choices=choices.sort_values(["cut_ms","level_id"]).reset_index(drop=True)
    c=st.columns([3,1,1])
    ix=c[0].selectbox("Caso",range(len(choices)),format_func=lambda i:f"{utc(choices.iloc[i].cut_ms).strftime('%H:%M')} UTC · {choices.iloc[i].label} · {choices.iloc[i].center:,.1f}",key="micro_atlas_case")
    pre=c[1].selectbox("Contexto PRE (h)",[2,4,8,12,24,48,72,120],index=4,key="micro_atlas_pre")
    detail=c[2].selectbox("Detalle PRE (min)",[15,30,60,120],index=1,key="micro_atlas_detail")
    post=30 if st.checkbox("Mostrar 30 min POST (sólo inspección retrospectiva)",False,key="micro_atlas_post") else 0
    r=choices.iloc[ix];cut=int(r.cut_ms);focus=r.to_dict()
    if is_retest:
        st.caption(f"Ruptura original: {utc(int(r.break_ms))} · banda congelada; etapa conocida recién al cierre seleccionado.")
    else:
        st.caption(f"Nivel {r.family} · primera disponibilidad {utc(int(r.level_first_known_ms))} · contacto {utc(cut)}")
    with st.expander("Ajustes de burbujas"):
        x=st.columns(2)
        min_quote=x[0].number_input("Notional mínimo USDT",min_value=1000.,value=25000.,step=5000.,key="micro_atlas_min_quote")
        max_bubbles=x[1].selectbox("Máximo de celdas",[100,250,500],index=1,key="micro_atlas_max_bubbles")
    left,right=st.columns([1,1])
    left.markdown("**Mapa horizontal · 5m**")
    left.plotly_chart(price_chart(b5,cut,focus,maps,pre,post,intervals,anchors),use_container_width=True)
    if intervals is not None:
        left.caption("Dorado: foco vigente; rombos: anclajes confirmados en el PRE. Otras líneas: niveles del mapa PRE con su historial de vigencia; huecos = inactivos. POST y retest discontinuos: referencia congelada, no vigencia futura.")
    else:
        left.caption("Vista anterior: líneas desde snapshot PRE. No representan toda la vigencia histórica.")
    right.markdown("**Reacción del precio · 1m y flujo**")
    if source.startswith("V151"):
        inspect_flow=f5;step=a.STEP
        right.caption("Flujo histórico a resolución 5m; sin inventar burbujas ni CVD de 1m.")
    else:
        inspect_flow=f1;step=v.MIN
        right.caption("Burbujas 5s × 1bp × lado, sólo minutos reconciliados. CVD reinicia tras huecos.")
    right.plotly_chart(detail_chart(b,inspect_flow,cells,cut,focus,detail,post,step,min_quote,max_bubbles),use_container_width=True)
    if focus["high"]>b[b.close_ms.between(cut-detail*v.MIN+v.MIN,cut+post*v.MIN)].high.max() or focus["low"]<b[b.close_ms.between(cut-detail*v.MIN+v.MIN,cut+post*v.MIN)].low.min():
        right.caption("Parte de la banda foco puede quedar fuera del zoom del detalle; consultá el mapa 5m.")
    if quality is not None:
        st.markdown("#### Historia estructural antes del contacto")
        qt=int(r.break_ms) if is_retest else cut
        qr=quality[quality.level_id.eq(r.level_id)&quality.contact_ms.eq(qt)]
        quality_panel(st,qr.iloc[0] if len(qr) else None,is_retest)
    right.caption("Banda dorada del detalle = referencia del caso, no prueba de vigencia en todo el intervalo.")
    fl=feature[feature.close_ms.eq(cut)]
    st.markdown("#### Diagnóstico al cierre del caso")
    z=fl.iloc[0] if len(fl) else None
    if z is None or not z.valid:
        st.warning("Flujo ausente o rechazado en el cierre. Sólo se muestran detecciones de precio.")
    else:
        c=st.columns(3)
        c[0].metric("Compra agresiva",money(z.buy_quote));c[1].metric("Venta agresiva",money(z.sell_quote));c[2].metric("Delta",money(z.delta_quote))
        if np.isfinite(z.buy_share):
            st.progress(float(np.clip(z.buy_share,0,1)),text=f"Agresión: compra {z.buy_share:.1%} · venta {z.sell_share:.1%}")
        c=st.columns(3)
        c[0].metric("Compras / mediana PRE 60m",ratio(z.buy_quote_ratio))
        c[1].metric("Ventas / mediana PRE 60m",ratio(z.sell_quote_ratio))
        c[2].metric("Cambio cierre a cierre",f"{z.price_change_bps:+.1f} bps")
    if not is_retest:
        c=st.columns(4)
        c[0].metric("Comp. PRE 30m",ratio(r.compression_30))
        c[1].metric("Comp. PRE 120m",ratio(r.compression_120))
        c[2].metric("Volumen / PRE 60m",ratio(r.volume_ratio))
        c[3].metric("ROOM",f"{r.room_pct:.2f}%" if np.isfinite(r.room_pct) else "—")
        st.caption(str(r.flow_state)+" · candidato exploratorio: defensa, agresión del lado del nivel ≥60%, ≥1,5× su mediana PRE y avance absoluto ≤0,35 ATR. Ruptura con agresión exige avance ≥0,5 ATR. Sin PnL ni ventaja validados.")
    with st.expander("Casos del día y exportación"):
        show=choices.assign(utc=utc(choices.cut_ms))
        names=[n for n in ["utc","label","center","family","episode_id","valid","adverse_share","adverse_ratio","advance_atr","flow_state","rule"] if n in show]
        st.dataframe(show[names],use_container_width=True)
        st.download_button("Exportar detecciones del filtro",show.to_csv(index=False).encode(),"lux_micro_btc_casos.csv")
