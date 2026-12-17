"""Read-only lifecycle and structural quality UI for the existing Atlas."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_structure_v12 as s

FOCUS="#e7bb65";BUY="#38c29a";SELL="#ea7180";MUTED="#aab4c4"
DIMENSIONS={"formation_min":"Separación entre anclajes (formación)","age_min":"Edad desde primera confirmación",
    "continuous_min":"Vigencia continua antes del contacto","anchor_count":"Anclajes confirmados",
    "prior_visits":"Visitas físicas anteriores finalizadas","last_rejection_bps":"Última salida de visita (bps)",
    "max_rejection_bps":"Mayor rechazo previo observado (bps)",
    "family":"Familia","room_pct":"ROOM al cierre de la regla original"}
STAGES={"BREAK":"Ruptura","DEFENSE":"Defensa / rebote","RETEST_DEFEND":"Retest defendido 5m"}

def utc(x):return pd.to_datetime(x,unit="ms",utc=True)

def manifest(folder):
    base=Path(folder)/s.DIR
    m=json.loads((base/"manifest.json").read_text())
    if m["version"]!=s.VERSION or m["atlas_sha256"]!=v.sha(Path(folder)/"atlas_manifest.json") or m["symbol"]!="BTCUSDT":
        raise ValueError("El historial estructural no corresponde al atlas actual")
    if m["detector_sha256"]!=v.sha(Path(v.__file__)):raise ValueError("Cambió el detector congelado")
    return base,m

def load_history(folder,read):
    base,m=manifest(folder)
    return tuple(read(str(base/n),m["hashes"][n]) for n in ("intervals.csv.gz","anchors.csv.gz","quality.csv.gz"))

def fmt(x,d=1,suffix=""):
    return f"{x:.{d}f}{suffix}" if np.isfinite(x) else "—"

def quality_panel(st,row,is_retest):
    if row is None:
        st.warning("No hay snapshot PRE de calidad para este caso.");return
    c=st.columns(4)
    c[0].metric("Anclajes confirmados",int(row.anchor_count))
    c[1].metric("Formación",fmt(row.formation_min/60,1," h"))
    c[2].metric("Edad confirmada",fmt(row.age_min/60,1," h"))
    c[3].metric("Vigencia continua",fmt(row.continuous_min/60,1," h"))
    if np.isfinite(row.active_share):
        st.progress(float(np.clip(row.active_share,0,1)),text=f"Activo {row.active_min/60:.1f} h de {row.age_min/60:.1f} h desde la primera confirmación")
    else:st.caption("Nivel recién disponible en el PRE; todavía no tiene historial de vigencia.")
    c=st.columns(4)
    c[0].metric("Visitas previas cerradas",int(row.prior_visits))
    c[1].metric("Salidas hacia lado original",int(row.prior_rejections))
    c[2].metric("Última salida",fmt(row.last_rejection_bps,1," bps"))
    c[3].metric("ROOM al cierre original",fmt(row.room_pct,2,"%"))
    st.caption(f"Último anclaje visible en PRE: {utc(int(row.last_anchor_ms)).strftime('%d/%m %H:%M UTC')} · {int(row.prior_touch_bars)} velas previas que tocaron la banda · máximo rechazo previo {fmt(row.max_rejection_bps,1,' bps')}" + (" · visita en curso antes del caso" if row.visit_open else "") + (f" · {int(row.range_windows)} ventanas de rango activas" if row.family=="RANGE" else ""))
    st.caption(("Calidad congelada al PRE de la ruptura original." if is_retest else "Calidad medida al cierre anterior al contacto.")+
        " Visita: secuencia de velas que intersectan la banda; se cierra en una vela sin intersección, mientras el nivel sigue activo. Salida positiva = hacia el lado de aproximación original. "
        "En formación, 0h con un solo anclaje significa que no hay una separación entre pivotes. No es una puntuación ni una señal.")

def lifecycle(fig,g,lo,cut,hi,focus,maps,intervals,anchors):
    """Only levels from the original PRE map + focus. Full causal active intervals,
    clipped to the selected case (POST is a dashed reference only)."""
    focus_id=focus["level_id"]
    m=maps[maps.cut_ms.eq(cut)].drop_duplicates("level_id")
    chosen={r.level_id:dict(center=r.center,low=r.low,high=r.high,side=r.side) for r in m.itertuples()
        if r.center>=g.low.min()*.995 and r.center<=g.high.max()*1.005}
    chosen[focus_id]=focus
    q=intervals[intervals.level_id.isin(chosen)&(intervals.start_ms<cut)&(intervals.end_ms>=lo)]
    for lid,z in q.groupby("level_id",sort=False):
        isfocus=lid==focus_id
        for r in z.itertuples():
            start=max(lo,int(r.start_ms));end=min(cut,int(r.end_ms))
            if end<=start:continue
            color=FOCUS if isfocus else SELL if r.side==1 else BUY
            if isfocus:
                fig.add_shape(type="rect",x0=utc(start),x1=utc(end),y0=r.low,y1=r.high,line=dict(color=color,width=.9),
                    fillcolor="rgba(231,187,101,.12)",layer="below")
            fig.add_trace(go.Scatter(x=[utc(start),utc(end)],y=[r.center,r.center],mode="lines",
                line=dict(color=color,width=2 if isfocus else 1.15,dash="solid" if isfocus else "dot"),
                name="Foco vigente" if isfocus else "Horizontal vigente",showlegend=False,
                hovertemplate=("%{y:,.1f}<br>Foco vigente" if isfocus else "%{y:,.1f}<br>Nivel vigente")+"<extra></extra>"))
    # Anchor markers are historical location, visible only if already confirmed by selected cut.
    # Use PRE for the focal anchor metadata, including original PRE break for a retest.
    known_cut=int(focus.get("break_ms",cut))-s.STEP
    zz=anchors[anchors.level_id.eq(focus_id)&(anchors.known_ms<=known_cut)&anchors.anchor_ms.between(lo,cut)]
    if len(zz):
        fig.add_trace(go.Scatter(x=utc(zz.anchor_ms),y=zz.price,mode="markers",
            marker=dict(symbol="diamond-open",size=9,color=FOCUS,line=dict(width=1.5)),
            customdata=utc(zz.known_ms).dt.strftime("%d/%m %H:%M UTC").to_numpy(),
            hovertemplate="Anclaje %{y:,.1f}<br>Confirmado %{customdata}<extra></extra>",showlegend=False))
    # A retest keeps the frozen break geometry. Do not portray inactive gaps as actual validity.
    if "break_ms" in focus:
        start=max(lo,int(focus["break_ms"]));end=cut
        if end>start:
            fig.add_trace(go.Scatter(x=[utc(start),utc(end)],y=[focus["center"]]*2,mode="lines",
                line=dict(color=FOCUS,dash="dash",width=1.1),showlegend=False,
                hovertemplate="Referencia congelada del retest %{y:,.1f}<extra></extra>"))
    if hi>cut:
        fig.add_shape(type="rect",x0=utc(cut),x1=utc(hi),y0=focus["low"],y1=focus["high"],
            line=dict(color=FOCUS,dash="dash",width=1),fillcolor="rgba(231,187,101,.05)",layer="below")
    # Show focus label at case timestamp; other levels in hover to avoid overlapping labels.
    fig.add_annotation(x=utc(cut),y=focus["center"],text=f"Foco {focus['center']:,.1f}",showarrow=False,
        xanchor="right",yshift=9,font=dict(color=FOCUS,size=11),bgcolor="rgba(0,0,0,.5)")
    return fig

def group_chart(q,dimension):
    if dimension in s.BINS:
        order=s.BINS[dimension][1]+["Sin dato"]
        q=q.assign(sort=q.bucket.map({x:i for i,x in enumerate(order)})).sort_values("sort")
    else:q=q.sort_values("bucket")
    fig=go.Figure(go.Bar(x=q.bucket,y=q.mean_bps,marker_color=[MUTED if not enough else BUY if x>=0 else SELL for x,enough in zip(q.mean_bps,q.enough)],
        text=[f"{x:+.1f} · n={n}" for x,n in zip(q.mean_bps,q.n)],textposition="auto",
        customdata=np.column_stack([q.n,q.days,q.uplift_bps]),hovertemplate="%{x}<br>%{y:.2f} bps netos<br>n=%{customdata[0]:.0f} · días=%{customdata[1]:.0f}<br>Diferencia vs todos %{customdata[2]:+.2f} bps<extra></extra>"))
    fig.add_hline(y=0,line_color=MUTED,line_width=1)
    if len(q):fig.add_hline(y=float(q.baseline_bps.iloc[0]),line_color=FOCUS,line_dash="dash",annotation_text="Todos")
    fig.update_layout(template="plotly_dark",height=350,margin=dict(l=10,r=15,t=25,b=15),yaxis_title="Media neta por oportunidad (bps)",showlegend=False)
    return fig

def render_quality(st,folder):
    st.subheader("Calidad de horizontales · 5m")
    st.caption("BTCUSDT · 1 sep – 11 dic 2026 UTC · estudio exploratorio de precio. No modifica el detector ni valida una estrategia.")
    @st.cache_data(show_spinner=False,max_entries=8)
    def read(path,digest):
        if v.sha(path)!=digest:raise ValueError("SHA mismatch: "+path)
        return pd.read_csv(path)
    try:
        base,m=manifest(folder);q=read(str(base/"matrix.csv.gz"),m["hashes"]["matrix.csv.gz"])
    except FileNotFoundError:
        st.info("Ejecutá el módulo de reconstrucción estructural V1.2.")
        st.code("python -u -m engine.live.data.quant_features_lux_micro_structure_v12",language="bash")
        return
    except (ValueError,OSError,KeyError) as exc:st.error(str(exc));return
    c=st.columns(4)
    c[0].metric("Niveles",f"{m['levels']:,}")
    c[1].metric("Intervalos de vigencia",f"{m['intervals']:,}")
    c[2].metric("Contactos auditados",f"{m['quality_rows']:,}")
    c[3].metric("Oportunidades evaluables",f"{m['post_evaluable']:,}")
    c=st.columns([1.5,1,1,1])
    stage=c[0].selectbox("Situación",list(STAGES),format_func=STAGES.get,key="mstr12_stage")
    direction=c[1].selectbox("Dirección",[1,-1],format_func=lambda x:"LONG" if x==1 else "SHORT",key="mstr12_side")
    horizon=c[2].selectbox("Salida temporal (min)",list(s.HORIZONS),index=0,key="mstr12_h")
    cost=c[3].selectbox("Costes",["base","stress"],format_func=lambda x:"Base · 10 bps RT" if x=="base" else "Estrés · 30 bps RT",key="mstr12_cost")
    c=st.columns([1.6,1,1])
    dim=c[0].selectbox("Característica estructural",list(DIMENSIONS),format_func=DIMENSIONS.get,key="mstr12_dim")
    periods={"ALL_PURGED":"102 días · unión purgada","2026-09":"Septiembre","2026-10":"Octubre","2026-11":"Noviembre","2026-12":"Diciembre 1–11"}
    per=c[1].selectbox("Período",list(periods),format_func=periods.get,key="mstr12_per")
    scope=c[2].selectbox("Familia evaluada",["ALL","PIVOT_CLUSTER","RANGE"],format_func=lambda x:{"ALL":"Todas","PIVOT_CLUSTER":"Sólo pivotes","RANGE":"Sólo extremos de rango"}[x],key="mstr12_scope")
    sel=q[(q.family_scope==scope)&(q.stage==stage)&(q.direction==direction)&(q.horizon==horizon)&(q.cost==cost)&(q.dimension==dim)]
    z=sel[sel.period.eq(per)]
    if z.empty:st.info("Sin muestra para esta combinación.");return
    st.plotly_chart(group_chart(z,dim),use_container_width=True)
    st.caption("Dorada discontinua: media de todas las oportunidades del mismo tipo, dirección, familia seleccionada y período. Gris: menos de 30 casos o 5 días. Las oportunidades pueden solaparse; no son una cartera.")
    st.markdown("**¿Se repite por mes?**")
    monthly=sel[sel.period.ne("ALL_PURGED")].copy()
    monthly["resultado"]=[f"{r.mean_bps:+.1f} bps · n={r.n}"+("" if r.enough else " *") for r in monthly.itertuples()]
    piv=monthly.pivot(index="bucket",columns="period",values="resultado").rename(columns=periods)
    st.dataframe(piv,use_container_width=True)
    st.caption("* Muestra reducida. No hay ranking de mejores umbrales ni optimización de combinaciones.")
    with st.expander("Detalle de la comparación"):
        st.dataframe(z[["bucket","n","days","mean_bps","median_bps","baseline_bps","uplift_bps","positive_pct","mfe_bps","mae_bps"]],hide_index=True,use_container_width=True)
        st.download_button("Exportar comparación",sel.to_csv(index=False).encode(),"lux_micro_estructura_comparacion.csv")
        st.caption("Entrada simulada un minuto después del cierre; salida temporal, sin TP/SL, sin apalancamiento, sin funding. Purga común de 60 minutos en cada frontera mensual. Retest usa la calidad PRE ruptura. No se usa aggTrades aquí: la investigación de flujo anterior sigue independiente.")
