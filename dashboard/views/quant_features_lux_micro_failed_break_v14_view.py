"""Frozen D-LONG research view. Only 30/45m, no adjustable filters."""
import re
import json
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from engine.live.data import quant_features_lux_micro_failed_break_v14 as f
from engine.live.data import quant_features_lux_micro_v1 as v

BUY="#38c29a";SELL="#ea7180";MUTED="#8595ad";FOCUS="#e7bb65"
LABELS={"NOV_DEV":"15–21 nov · desarrollo","NOV_CHECK":"22–29 nov · comprobación",
        "NOV_ALL":"15–29 nov · referencia","DEC_HOLDOUT":"1–11 dic · nueva ventana"}
COHORTS={"price_all":"Sólo precio","matched":"Precio con flujo evaluable","flow":"Confirma flujo","flow_fail":"Flujo no confirma"}
ASSESS={"INSUFFICIENT":"Muestra insuficiente","NOT_POSITIVE_BASE":"No positivo con costes base",
        "BASE_ONLY":"Positivo base, no bajo estrés","DEC_STRESS_POSITIVE_NOV_NOT":"Diciembre positivo bajo estrés; noviembre no",
        "PROMISING_REQUIRES_NEW_TEST":"Prometedor; requiere otro período nuevo"}

def utc(x):return pd.to_datetime(x,unit="ms",utc=True)
def fmt(x,d=2,suffix=""):return f"{x:+.{d}f}{suffix}" if np.isfinite(x) else "—"
def percent(x):return f"{x:.0%}" if np.isfinite(x) else "—"

def cohorts_chart(z):
    x=z.set_index("cohort").reindex(list(COHORTS)).reset_index()
    x=x[x.n.fillna(0)>0]
    fig=go.Figure(go.Bar(x=[COHORTS[k] for k in x.cohort],y=x.mean_bps,
        text=[f"{r.mean_bps:+.1f} bps · n={r.n:.0f}" for r in x.itertuples()],textposition="auto",
        marker_color=[MUTED if k in ("price_all","matched") else BUY if k=="flow" else SELL for k in x.cohort],
        customdata=np.column_stack([x.n,x.days]),hovertemplate="%{x}<br>%{y:+.2f} bps<br>n=%{customdata[0]:.0f} · días %{customdata[1]:.0f}<extra></extra>"))
    fig.add_hline(y=0,line_width=1,line_color=MUTED)
    fig.update_layout(template="plotly_dark",height=325,margin=dict(l=10,r=10,t=20,b=10),yaxis_title="Media neta / oportunidad")
    return fig

def equity_chart(ledger,period):
    fig=go.Figure()
    for name,color in (("flow",BUY),("flow_fail",SELL),("matched",MUTED)):
        z=ledger[ledger.cohort.eq(name)].sort_values("exit_ms")
        if z.empty:continue
        x=[utc(v.ms(f.BOUNDS[period][0])),*utc(z.exit_ms).to_list()]
        y=[1000.,*z.equity.to_list()]
        fig.add_trace(go.Scatter(x=x,y=y,mode="lines",line=dict(color=color,width=2),name=COHORTS[name],line_shape="hv"))
    fig.add_hline(y=1000,line_width=1,line_color=MUTED,line_dash="dot")
    fig.update_layout(template="plotly_dark",height=330,margin=dict(l=10,r=10,t=20,b=10),yaxis_title="Capital simulado (USDT)",legend=dict(orientation="h",y=1.08))
    return fig

def case_chart(price,minutes,grid,r,h,post):
    t=int(r.decision_ms);lo=t-20*v.MIN;hi=t+(h+1)*v.MIN if post else t
    p=price[price.close_ms.between(lo+v.MIN,hi)]
    m=minutes[minutes.close_ms.between(lo+v.MIN,hi)].copy()
    # Explicit gaps in observed time (including start of period).
    valid=m.valid.eq(True)
    segments=(m.close_ms.diff().ne(v.MIN)|~valid|~valid.shift(fill_value=False)).cumsum()
    m["cvd"]=m.delta_quote.where(valid).groupby(segments).cumsum()
    z=grid[grid.time_ms.between(lo,hi-5000)]
    fig=make_subplots(rows=3,cols=1,shared_xaxes=True,row_heights=[.60,.22,.18],vertical_spacing=.035)
    fig.add_trace(go.Candlestick(x=utc(p.close_ms-v.MIN//2),open=p.open,high=p.high,low=p.low,close=p.close,
        increasing_line_color=BUY,decreasing_line_color=SELL,name="Precio 1m"),row=1,col=1)
    # A level is drawn only from its availability t-2, not from an earlier bar.
    fig.add_shape(type="line",x0=utc(t-2*v.MIN),x1=utc(hi),y0=r.range_lo,y1=r.range_lo,
        line=dict(color=FOCUS,dash="dot",width=2),row=1,col=1)
    fig.add_annotation(x=utc(t),y=r.range_lo,text=f"Mínimo PRE {r.range_lo:,.1f}",showarrow=False,xanchor="right",yshift=9,font=dict(color=FOCUS),row=1,col=1)
    fig.add_trace(go.Bar(x=utc(z.time_ms+2500),y=z.buy_quote,marker_color=BUY,width=4500,name="Compras 5s"),row=2,col=1)
    fig.add_trace(go.Bar(x=utc(z.time_ms+2500),y=-z.sell_quote,marker_color=SELL,width=4500,name="Ventas 5s"),row=2,col=1)
    for i,(_,q) in enumerate(m[m.cvd.notna()].groupby(segments)):
        fig.add_trace(go.Scatter(x=utc(q.close_ms-v.MIN//2),y=q.cvd,mode="lines+markers",marker=dict(size=3),
            line=dict(color="#b3a5ff"),name="CVD 1m",showlegend=i==0),row=3,col=1)
    for ms in m.loc[~valid,"close_ms"]:
        fig.add_vrect(x0=utc(int(ms)-v.MIN),x1=utc(int(ms)),opacity=.12,fillcolor=MUTED,line_width=0,row="all",col=1)
    fig.add_vline(x=utc(t-v.MIN),line_color=SELL,line_dash="dot",row="all",col=1)
    fig.add_vline(x=utc(t),line_color=FOCUS,line_width=1,row="all",col=1)
    if post:
        fig.add_vrect(x0=utc(t),x1=utc(hi),opacity=.06,fillcolor=MUTED,line_width=0,row="all",col=1)
        fig.add_vline(x=utc(int(r.entry_ms)),line_color=BUY,line_dash="dash",row="all",col=1)
    for i in (1,2,3):fig.update_xaxes(range=[utc(lo),utc(hi)],row=i,col=1)
    fig.update_yaxes(side="right",row=1,col=1)
    fig.update_yaxes(title_text="USDT / 5s",row=2,col=1)
    fig.update_yaxes(title_text="CVD USDT",row=3,col=1)
    fig.update_layout(template="plotly_dark",height=590,barmode="relative",xaxis_rangeslider_visible=False,
        margin=dict(l=10,r=15,t=25,b=10),legend=dict(orientation="h",y=1.06))
    return fig

def render_failed_break_v14(st,folder):
    folder=Path(folder);base=folder/"failed_break_v14"
    st.subheader("LUX Micro V1.4 · Failed Break Recovery")
    st.caption("BTCUSDT · D-LONG congelada · sin requisito de horizontal LUX ni ráfaga de segundos. Investigación histórica, no órdenes.")
    st.markdown("**Ruptura de mínimo local → ventas agresivas → recuperación → confirmación compradora**")
    c=st.columns(4)
    c[0].metric("Rango PRE","15m")
    c[1].metric("Venta agresiva","≥60%")
    c[2].metric("Ventas / mediana","≥1,5×")
    c[3].metric("Compra al recuperar","≥55%")
    @st.cache_data(show_spinner=False,max_entries=12)
    def read(path,digest):
        if v.sha(path)!=digest:raise ValueError("SHA mismatch "+path)
        return pd.read_csv(path,float_precision="round_trip")
    available=[k for k in ("validation","reference") if (base/k/"latest.json").exists()]
    if not available:
        st.info("Primero ejecutá V1.4 de referencia; diciembre se publicará tras reconstruir los 11 días.")
        st.code("python -u -m engine.live.data.quant_features_lux_micro_failed_break_v14 --nov-only",language="bash")
        return
    mode=st.radio("Corrida",available,format_func=lambda k:"Noviembre + diciembre" if k=="validation" else "Sólo referencia de noviembre",horizontal=True,key="fbr14_mode")
    try:
        rid=json.loads((base/mode/"latest.json").read_text())["run"]
        if not re.fullmatch(r"[0-9a-f]{16}",rid):raise ValueError("Invalid run id")
        root=base/mode/rid;man=json.loads((root/"manifest.json").read_text())
        if man["version"]!=f.VERSION or man["mode"]!=mode or man["parents"]["atlas_sha256"]!=v.sha(folder/"atlas_manifest.json"):
            raise ValueError("El atlas no coincide con esta corrida")
        def get(n):return read(str(root/n),man["hashes"][n])
        mx=get("matrix.csv.gz");cov=get("coverage.csv")
    except (ValueError,KeyError,OSError) as exc:st.error(str(exc));return
    for w,z in cov.groupby("window",sort=False):
        total=int(z.required.sum());ok=int(z.valid.sum())
        st.progress(ok/total,text=f"{'Noviembre' if w=='NOV' else 'Diciembre'}: {ok:,}/{total:,} minutos conciliados ({ok/total:.1%})")
    if mode=="reference":st.info("Diciembre pendiente. No interpretar la referencia retrospectiva como validación.")
    else:
        for x in man["assessment"]:
            st.write(f"**{x['horizon']}m · {ASSESS[x['status']]}**")
        st.caption("45m es la hipótesis primaria retrospectivamente elegida; 30m su comparación. Diciembre es una comprobación cronológica nueva para esta regla, no una validación ciega de todo el laboratorio.")
    tabs=st.columns([2,1,1])
    periods=[k for k in LABELS if k in set(mx.period)]
    period=tabs[0].selectbox("Período",periods,index=len(periods)-1,format_func=LABELS.get,key="fbr14_period")
    h=tabs[1].selectbox("Salida temporal",list(f.HORIZONS),index=1,format_func=lambda x:f"{x}m",key="fbr14_h")
    cost=tabs[2].selectbox("Costes",["base","stress"],format_func=lambda x:"Base · 10 bps RT" if x=="base" else "Estrés · 30 bps RT",key="fbr14_cost")
    m=mx[(mx.period==period)&(mx.horizon==h)&(mx.cost==cost)]
    row=m[m.cohort.eq("flow")].iloc[0]
    c=st.columns(4)
    c[0].metric("Oportunidades / ejecutadas",f"{int(row.n)} / {int(row.executed)}")
    c[1].metric("Media por oportunidad",fmt(row.mean_bps,2," bps"))
    c[2].metric("Cartera x1",fmt(row.portfolio_pct,2,"%"))
    c[3].metric("DD al cierre",fmt(row.dd_pct,2,"%"))
    c=st.columns(3)
    c[0].metric("Diferencia contra no confirma",fmt(row.uplift_bps,1," bps"))
    c[1].metric("Días con mejora",f"{int(row.paired_positive_days)}/{int(row.paired_days)}")
    c[2].metric("Sin mejor día · media",fmt(row.no_best_day_mean_bps,1," bps"))
    if not row.enough:st.warning("Muestra insuficiente: exige 30 casos y 5 días tanto en pasa como en falla.")
    left,right=st.columns(2)
    left.plotly_chart(cohorts_chart(m),use_container_width=True)
    ledger=get("ledger.csv.gz")
    right.plotly_chart(equity_chart(ledger[(ledger.period==period)&(ledger.horizon==h)&(ledger.cost==cost)],period),use_container_width=True)
    st.caption("Cada curva es una simulación independiente x1 con un slot, sin funding. La media por oportunidad permite solapes; la cartera no.")
    st.markdown("**Comparación congelada de 30 y 45 minutos**")
    rows=mx[mx.cohort.eq("flow")].copy()
    rows["result"]=[f"{r.mean_bps:+.2f} bps · n={int(r.n)}" if r.n else "—" for r in rows.itertuples()]
    st.dataframe(rows.pivot(index=["horizon","cost"],columns="period",values="result").rename(columns=LABELS),use_container_width=True)
    with st.expander("Detalle diario y robustez"):
        daily=get("daily.csv.gz");d=daily[(daily.period==period)&(daily.horizon==h)&(daily.cost==cost)&daily.cohort.isin(["flow","flow_fail"])]
        if not d.empty:st.dataframe(d.pivot(index="day",columns="cohort",values="mean_bps").rename(columns=COHORTS),use_container_width=True)
        st.dataframe(m,use_container_width=True,hide_index=True)
        st.download_button("Exportar matriz V1.4",mx.to_csv(index=False).encode(),"lux_micro_failed_break_v14.csv")
    st.markdown("#### Inspección de la ruptura")
    ev=get("events.csv.gz");ev=ev[ev.post_evaluable.eq(True)]
    ev=ev[ev.period.str.startswith("NOV")] if period=="NOV_ALL" else ev[ev.period.eq(period)]
    c=st.columns([1,2,1])
    cohort=c[0].selectbox("Grupo",list(COHORTS),index=2,format_func=COHORTS.get,key="fbr14_cohort")
    ev=ev[f.cohort_masks(ev)[cohort]].reset_index(drop=True)
    if ev.empty:st.info("Sin casos en este grupo.");return
    i=c[1].selectbox("Caso UTC",range(len(ev)),format_func=lambda j:f"{utc(int(ev.iloc[j].decision_ms)).strftime('%d/%m %H:%M')} · {ev.iloc[j].close:,.1f}",key="fbr14_case")
    post=c[2].checkbox("Mostrar POST",False,key="fbr14_post")
    r=ev.iloc[i]
    c=st.columns(4)
    c[0].metric("Venta en ruptura",percent(r.impulse_share))
    c[1].metric("Ventas / baseline",fmt(r.impulse_ratio,2,"×"))
    c[2].metric("Compra confirmación",percent(r.confirm_share))
    c[3].metric("Profundidad ruptura",fmt(r.break_depth_bps,1," bps"))
    if not r.eligible:st.warning("Flujo no evaluable; no cuenta como no confirmación.")
    try:
        price=read(str(folder/"bars_1m.csv.gz"),man["parents"]["price_sha256"])
        st.plotly_chart(case_chart(price,get("minutes.csv.gz"),get("flow5s.csv.gz"),r,h,post),use_container_width=True)
        if post:
            d=get("outcomes.csv.gz");x=d[(d.event_id==r.event_id)&(d.horizon==h)&(d.cost==cost)]
            if len(x):st.caption(f"Resultado simulado: {fmt(x.iloc[0].net_bps,2,' bps')} · MFE {fmt(x.iloc[0].mfe_bps,1,' bps')} · MAE {fmt(x.iloc[0].mae_bps,1,' bps')}.")
    except (OSError,ValueError,KeyError) as exc:st.error(str(exc));return
    st.caption("Dorado: mínimo conocido en t−2. Rojo: cierre de ruptura. Línea dorada vertical: recuperación. POST sólo retrospectivo, entrada simulada un minuto después. Gris: minuto no conciliado o tramo POST.")
