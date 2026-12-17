"""Historical sequence comparison and case inspector. No trading controls."""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_sequential_v13 as seq

BUY="#38c29a";SELL="#ea7180";FOCUS="#e7bb65";MUTED="#8493a8"
LABELS={"A_ABSORPTION":"A · Absorción + reacción","B_CONTINUATION":"B · Continuación agresiva",
        "C_EXHAUSTION":"C · Agotamiento + reacción","D_FAILED_BREAK":"D · Falsa ruptura"}
COHORT_LABELS={"price_all":"Precio (todos)","matched":"Precio (flujo evaluable)","horizontal":"Precio + horizontal",
    "quality_horizontal":"Precio + horizontal de calidad","flow":"Flujo (sin exigir horizontal)","flow_no_horizontal":"Flujo sin horizontal",
    "flow_horizontal":"Flujo + horizontal","flow_quality":"Flujo + horizontal de calidad","flow_fail":"Flujo no cumple",
    "horizontal_flow_fail":"Horizontal, flujo no cumple","quality_flow_fail":"Calidad, flujo no cumple"}
COMPARE=["matched","horizontal","quality_horizontal","flow","flow_no_horizontal","flow_horizontal","flow_quality"]
PERIODS={"DEV":"15–21 nov · desarrollo","CHECK":"22–29 nov · comprobación","ALL_PURGED":"15–29 nov · unión purgada"}

def utc(x):return pd.to_datetime(x,unit="ms",utc=True)
def fmt(x,suffix="",d=2):return f"{x:+.{d}f}{suffix}" if np.isfinite(x) else "—"
def pct(x):return f"{x:.0%}" if np.isfinite(x) else "—"
def mult(x):return f"{x:.2f}×" if np.isfinite(x) else "—"

def comparison(z):
    g=z[z.cohort.isin(COMPARE)].set_index("cohort").reindex(COMPARE).reset_index()
    g=g[g.n.fillna(0)>0]
    fig=go.Figure(go.Bar(x=[COHORT_LABELS[k] for k in g.cohort],y=g.mean_bps,
        marker_color=[MUTED if not ok else BUY if y>0 else SELL for ok,y in zip(g.enough,g.mean_bps)],
        customdata=np.column_stack([g.n,g.days,g.executed,g.uplift_bps]),
        text=[f"{y:+.1f} · n={n:.0f}" for y,n in zip(g.mean_bps,g.n)],textposition="auto",
        hovertemplate="%{x}<br>%{y:.2f} bps netos<br>n=%{customdata[0]:.0f} · días %{customdata[1]:.0f}<br>ejecuciones %{customdata[2]:.0f}<br>vs referencia %{customdata[3]:+.2f} bps<extra></extra>"))
    fig.add_hline(y=0,line_color=MUTED,line_width=1)
    fig.update_layout(template="plotly_dark",height=350,margin=dict(l=10,r=15,t=15,b=20),yaxis_title="Media neta por oportunidad · bps",showlegend=False)
    return fig

def case_chart(price,minutes,grid,r,post):
    t=int(r.decision_ms);lo=t-15*v.MIN;hi=t+(30*v.MIN if post else 0)
    p=price[price.close_ms.between(lo+v.MIN,hi)]
    f=minutes[minutes.close_ms.between(lo+v.MIN,hi)].copy()
    x=grid[grid.time_ms.between(lo,hi-5000)].copy()
    valid=f.valid.eq(True);s=(~valid|~valid.shift(fill_value=False)|f.close_ms.diff().ne(v.MIN)).cumsum()
    f["cvd"]=f.delta_quote.where(valid).groupby(s).cumsum()
    fig=make_subplots(rows=3,cols=1,shared_xaxes=True,row_heights=[.57,.24,.19],vertical_spacing=.035)
    fig.add_trace(go.Candlestick(x=utc(p.close_ms-v.MIN//2),open=p.open,high=p.high,low=p.low,close=p.close,
        increasing_line_color=BUY,decreasing_line_color=SELL,name="Precio 1m"),row=1,col=1)
    if r.horizontal:
        fig.add_shape(type="rect",x0=utc(int(r.setup_ms)),x1=utc(hi),y0=r.level_low,y1=r.level_high,
            fillcolor="rgba(231,187,101,.11)",line=dict(color=FOCUS,dash="dot",width=1),row=1,col=1)
    # Subminute flow = reconciled bucket notional only, never synthetic 5s OHLC.
    fig.add_trace(go.Bar(x=utc(x.time_ms+2500),y=x.buy_quote,marker_color=BUY,name="Compra 5s",width=4500),row=2,col=1)
    fig.add_trace(go.Bar(x=utc(x.time_ms+2500),y=-x.sell_quote,marker_color=SELL,name="Venta 5s",width=4500),row=2,col=1)
    for i,(_,z) in enumerate(f[f.cvd.notna()].groupby(s)):
        fig.add_trace(go.Scatter(x=utc(z.close_ms-v.MIN//2),y=z.cvd,mode="lines+markers",
            marker=dict(size=3),line=dict(color="#b3a5ff",width=1.5),name="CVD 1m por tramo",showlegend=i==0),row=3,col=1)
    # Explicit invalid minute shading; never plot as zero.
    for ms in f.loc[~valid,"close_ms"]:
        fig.add_vrect(x0=utc(int(ms)-v.MIN),x1=utc(int(ms)),fillcolor=MUTED,opacity=.12,line_width=0,row="all",col=1)
    for ts,color,dash in [(r.setup_ms,MUTED,"dot"),(t-v.MIN,FOCUS,"dot"),(t,FOCUS,"solid")]:
        fig.add_vline(x=utc(int(ts)),line_color=color,line_dash=dash,line_width=1,row="all",col=1)
    if post:
        fig.add_vrect(x0=utc(t),x1=utc(hi),fillcolor=MUTED,opacity=.06,line_width=0,row="all",col=1)
        fig.add_vline(x=utc(int(r.entry_ms)),line_color=BUY,line_dash="dash",line_width=1,row="all",col=1)
    for i in (1,2,3):fig.update_xaxes(range=[utc(lo),utc(hi)],row=i,col=1)
    fig.update_yaxes(side="right",row=1,col=1)
    fig.update_yaxes(title_text="USDT / 5s",row=2,col=1)
    fig.update_yaxes(title_text="CVD USDT",row=3,col=1)
    fig.update_layout(template="plotly_dark",height=590,barmode="relative",xaxis_rangeslider_visible=False,
        margin=dict(l=10,r=15,t=25,b=15),legend=dict(orientation="h",y=1.06),hovermode="closest")
    return fig

def render_seq13(st,folder):
    folder=Path(folder);base=folder/"sequential_v13"
    st.subheader("LUX Micro V1.3 · Secuencias de Order Flow")
    st.caption("BTCUSDT · Binance USD-M · experimentos fijos con precio, flujo y estructura. No son recomendaciones de entrada ni resultados fuera de muestra ciegos.")
    @st.cache_data(show_spinner=False,max_entries=12)
    def read(path,digest):
        if v.sha(path)!=digest:raise ValueError("SHA mismatch: "+path)
        return pd.read_csv(path,float_precision="round_trip")
    if not (base/"latest.json").exists():
        st.info("Aún no hay estudio V1.3. Requiere los 15 días completos de archivos reconstruidos y el historial V1.2.")
        st.code("python -u -m engine.live.data.quant_features_lux_micro_sequential_v13",language="bash")
        return
    try:
        rid=json.loads((base/"latest.json").read_text())["run"]
        if not re.fullmatch(r"[0-9a-f]{16}",rid):raise ValueError("Invalid run id")
        target=base/rid;man=json.loads((target/"manifest.json").read_text())
        if man["version"]!=seq.VERSION or man["parents"]["atlas_sha256"]!=v.sha(folder/"atlas_manifest.json") or man["parents"]["structure_sha256"]!=v.sha(folder/"structure_v12"/"manifest.json"):
            raise ValueError("Cambió el atlas o la reconstrucción estructural")
        def get(name):return read(str(target/name),man["hashes"][name])
        mx=get("matrix.csv.gz");cov=get("coverage.csv")
    except (ValueError,KeyError,OSError) as exc:st.error(str(exc));return
    c=st.columns(4)
    c[0].metric("Días auditados",man["days"])
    c[1].metric("Minutos reconciliados",f"{man['valid_minutes']/man['required_minutes']:.1%}")
    c[2].metric("Oportunidades de precio",f"{man['opportunities']:,}")
    c[3].metric("Secuencias de flujo",f"{man['flow_candidates']:,}")
    st.progress(man["valid_minutes"]/man["required_minutes"],text=f"{man['valid_minutes']:,}/{man['required_minutes']:,} minutos válidos. El estudio exige además siete minutos consecutivos y baseline.")
    with st.expander("Cobertura y reglas fijas"):
        st.dataframe(cov,use_container_width=True,hide_index=True)
        st.caption("No se rellenan minutos rechazados. Ráfagas 5/15/30s son del último minuto PRE y se comparan con el máximo por minuto de los 60 minutos previos, excluyendo todo el setup. Sin libro L2 ni trayectoria intrasegundo.")
    c=st.columns([1.7,1,1,1])
    rule=c[0].selectbox("Secuencia",list(LABELS),format_func=LABELS.get,key="sq13_rule")
    direction=c[1].selectbox("Dirección",[1,-1],format_func=lambda x:"LONG" if x==1 else "SHORT",key="sq13_side")
    pulse=c[2].selectbox("Ráfaga adicional (seg)",list(seq.PULSES),format_func=lambda x:"Sin filtro" if x==0 else str(x),key="sq13_pulse")
    horizon=c[3].selectbox("Horizonte (min)",list(seq.HORIZONS),index=2,key="sq13_h")
    c=st.columns([1.6,1,1])
    period=c[0].selectbox("Período",list(PERIODS),index=1,format_func=PERIODS.get,key="sq13_per")
    barrier=c[1].selectbox("TP / SL (%)",list(seq.BARRIERS),format_func=lambda x:"Sólo tiempo" if x[0]==0 else f"{x[0]} / {x[1]}",key="sq13_barrier")
    cost=c[2].selectbox("Costes",["base","stress"],index=1,format_func=lambda x:"Base · 10 bps RT" if x=="base" else "Estrés · 30 bps RT",key="sq13_cost")
    m=mx[(mx.rule==rule)&(mx.direction==direction)&(mx.pulse==pulse)&(mx.horizon==horizon)&(mx.tp==barrier[0])&(mx.sl==barrier[1])&(mx.cost==cost)]
    z=m[m.period.eq(period)]
    if z.empty:st.info("No hay oportunidades de precio en este grupo.");return
    st.plotly_chart(comparison(z),use_container_width=True)
    st.caption("Comparación a igual universo de precio. Los grupos se solapan; gris = menos de 30 casos o 5 días en grupo/referencia. 'Flujo' no exige horizontal pero sí confirmación de precio.")
    choice=st.selectbox("Variante a inspeccionar",list(COHORT_LABELS),index=4,format_func=COHORT_LABELS.get,key="sq13_cohort")
    row=z[z.cohort.eq(choice)].iloc[0]
    c=st.columns(4)
    c[0].metric("Casos evaluables",int(row.n))
    c[1].metric("Media neta",fmt(row.mean_bps," bps",1))
    c[2].metric("Diferencia vs referencia",fmt(row.uplift_bps," bps",1),help=COHORT_LABELS[row.reference])
    c[3].metric("Cartera independiente x1",fmt(row.portfolio_pct,"%",2))
    st.caption(f"Un slot · {int(row.executed)} operaciones no solapadas · DD al cierre {fmt(row.dd_pct,'%')} · {int(row.ambiguities)} velas TP/SL ambiguas (resueltas por SL). Sin funding ni liquidaciones.")
    if not bool(row.enough):st.warning("Muestra insuficiente: no interpretar como ventaja validada.")
    st.markdown("**Desarrollo frente a comprobación**")
    q=m[m.cohort.isin(COMPARE)&m.period.isin(["DEV","CHECK"])].copy()
    q["Resultado"]=[f"{r.mean_bps:+.1f} bps · n={r.n}" + ("" if r.enough else " *") if r.n else "—" for r in q.itertuples()]
    st.dataframe(q.pivot(index="cohort",columns="period",values="Resultado").rename(index=COHORT_LABELS,columns=PERIODS),use_container_width=True)
    with st.expander("Matriz, resultados y ranking DEV"):
        st.dataframe(z[["cohort","n","days","mean_bps","median_bps","positive_pct","daily_bps","reference","reference_bps","uplift_bps","paired_days","paired_uplift_bps","executed","portfolio_pct","dd_pct","pf"]],hide_index=True,use_container_width=True)
        ranking=get("ranking.csv.gz")
        st.dataframe(ranking.head(50)[["dev_rank","rule","direction","pulse","horizon","tp","sl","cohort","n","mean_bps","check_n","check_mean_bps","check_enough"]],hide_index=True,use_container_width=True)
        st.caption("Ranking retrospectivo por desarrollo solamente. CHECK agregado después, previamente conocido; no autoriza el paso a LIVE.")
        st.download_button("Exportar matriz seleccionada",m.to_csv(index=False).encode(),"lux_micro_seq13_comparacion.csv")
    st.markdown("#### Inspección de una secuencia")
    try:
        events=get("events.csv.gz")
        e=events[(events.rule==rule)&(events.direction==direction)&events.post_evaluable.eq(True)]
        if period!="ALL_PURGED":e=e[e.period.eq(period)]
        e=e[seq.masks(e,pulse)[choice]].reset_index(drop=True)
    except (ValueError,OSError,KeyError) as exc:st.error(str(exc));return
    if e.empty:st.info("No hay casos en esta variante.");return
    c=st.columns([3,1])
    i=c[0].selectbox("Caso UTC",range(len(e)),format_func=lambda i:f"{utc(int(e.iloc[i].decision_ms)).strftime('%d/%m %H:%M')} · {e.iloc[i].close:,.1f}",key="sq13_case")
    post=c[1].checkbox("Mostrar POST 30m",False,key="sq13_post")
    r=e.iloc[i]
    c=st.columns(4)
    c[0].metric("Agresión previa",pct(r.impulse_share))
    c[1].metric("Volumen relativo",mult(r.impulse_ratio))
    c[2].metric("Agresión confirmación",pct(r.confirm_share))
    c[3].metric("Precio PRE / ATR",fmt(r.recent_move/r.atr,"×"))
    if pulse:
        st.caption(f"Pico {pulse}s: {mult(r[f'burst_ratio_{pulse}'])} · cuota del agresor {pct(r[f'burst_share_{pulse}'])}.")
    if r.rule=="C_EXHAUSTION":st.caption(f"Eficiencia reciente / previa: {mult(r.efficiency_ratio)} · bps por millón de USDT del agresor.")
    if r.horizontal:st.caption(f"Horizontal congelado {r.level_center:,.1f} · {int(r.level_anchors)} anclajes al inicio · formación {r.level_formation_min/60:.1f}h · actividad continua {r.level_continuous_min/60:.1f}h.")
    else:st.caption("Sin horizontal que cumpla esta secuencia; conserva el patrón de precio local.")
    if not r.eligible:st.warning("Flujo no evaluable en esta oportunidad; no se interpreta como ausencia de agresión.")
    try:
        price=read(str(folder/"bars_1m.csv.gz"),man["parents"]["price_sha256"])
        minutes=get("minutes.csv.gz");grid=get("flow5s.csv.gz")
        st.plotly_chart(case_chart(price,minutes,grid,r,post),use_container_width=True)
    except (ValueError,OSError,KeyError) as exc:st.error(str(exc));return
    st.caption("Líneas: comienzo del setup, último PRE y decisión. Entrada simulada un minuto después (visible en POST). Área gris = datos no conciliados o, después de decisión, inspección retrospectiva. Banda dorada = geometría de referencia, no vigencia futura.")
    if post and barrier==(0.,0.):
        detail=get("outcomes_time.csv.gz");d=detail[(detail.event_id==r.event_id)&(detail.horizon==horizon)&(detail.cost==cost)]
        if len(d):st.caption(f"Resultado temporal simulado: {fmt(d.iloc[0].net_bps,' bps')} · MFE {fmt(d.iloc[0].mfe_bps,' bps')} · MAE {fmt(d.iloc[0].mae_bps,' bps')}.")
