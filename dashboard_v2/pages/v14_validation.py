"""Explorador del protocolo V1.4.0 y de sus tres cohortes."""
import json
from pathlib import Path

import duckdb
import pandas as pd
import altair as alt
import streamlit as st

ROOT = Path(__file__).resolve().parents[1] / "v14"
COHORTS = {"Panel original": "results", "Activos restantes": "rest", "Universo completo": "full"}
PERIODS = ["explore", "check", "forward"]
FLOW = "Flow quintil superior"


def load(directory, name):
    path = directory / (name + ".csv")
    return read_csv(str(path), path.stat().st_mtime_ns)


@st.cache_data
def read_csv(path, version):
    return pd.read_csv(path)


def table(df):
    st.dataframe(df, width="stretch", hide_index=True)


def query(sql, params):
    with duckdb.connect(config={"memory_limit":"512MB","threads":2}) as db:
        return db.execute(sql, params).df()


def utc(df):
    for col in ["available_at", "label_available_at"]:
        if col in df:
            df[col] = pd.to_datetime(df[col], unit="ms", utc=True)
    return df


def render():
    st.title("V1.4.0 · Validación temporal")
    selection = st.radio("Universo", list(COHORTS), horizontal=True)
    cohort = COHORTS[selection]
    out = ROOT / cohort
    source = ROOT / ("full" if cohort == "rest" else cohort)
    required = ["summary.json"] + [name + ".csv" for name in (
        "counts", "conditional", "matched", "within_asset", "weekly", "assets", "incremental")]
    missing = [name for name in required if not (out / name).is_file()]
    if missing:
        st.warning(f"{selection} pendiente. Faltan resultados en v14/{cohort}/: {', '.join(missing)}.")
        return
    meta = json.loads((out / "summary.json").read_text())
    symbols = sorted(meta["requested_symbols"])
    if cohort == "rest":
        panel_file = ROOT / "results" / "summary.json"
        if not panel_file.is_file():
            st.warning("Falta el manifiesto del panel necesario para identificar los activos restantes.")
            return
        symbols = sorted(set(symbols) - set(json.loads(panel_file.read_text())["requested_symbols"]))
    st.caption("Exploración · 2 sep–16 oct | Contraste · 17 oct–30 nov | Forward · 1–28 dic 2026 UTC. "
               "Diciembre incluye el panel ya observado.")
    st.info(f"{selection} · {len(symbols)} símbolos solicitados. " + {
        "results": "Ranking y ajuste histórico de los modelos sobre el panel.",
        "full": "Ranking y ajuste histórico de los modelos sobre el universo completo.",
        "rest": "Se excluyen los activos del panel. Se conservan el ranking y los modelos del universo completo.",
    }[cohort])
    counts = load(out, "counts")
    a, b, c = st.columns(3)
    a.metric("Archivos verificados", f"{meta['archive_status'].get('verified', 0):,}")
    b.metric("Velas 1m auditadas", f"{meta['raw_rows']:,}")
    c.metric("Observaciones forward · ambos horizontes", f"{counts.loc[counts.split.eq('forward'), 'n'].sum():,}")
    mode = st.radio("Vista", ["Comparación", "Estabilidad", "Modelos", "Inspector", "Replay causal", "Auditoría"],
                    horizontal=True)
    if mode == "Auditoría":
        table(counts)
        st.json({k: v for k, v in meta.items() if k not in ["requested_symbols", "counts"]})
        coverage = out / "coverage.csv"
        if coverage.is_file():
            coverage_df = load(out, "coverage")
            table(coverage_df.groupby("status").size().rename("archivos").reset_index())
            audit_sym = st.selectbox("Auditar símbolo", symbols)
            table(coverage_df[coverage_df.symbol.eq(audit_sym)])
            st.download_button("Descargar cobertura CSV", coverage.read_bytes(), f"v14_{cohort}_coverage.csv")
        if cohort != "results" and (source / "instrument_audit.csv").exists():
            audit = load(source, "instrument_audit")
            table(audit[audit.symbol.isin(symbols)])
        st.markdown((ROOT / "PROTOCOL.md").read_text())
        return
    if mode == "Replay causal":
        snapshot = source / "snapshots.parquet"
        if not snapshot.is_file():
            st.warning("Snapshots forward pendientes.")
            return
        day = select_day()
        start = pd.Timestamp(day, tz="UTC").value // 10**6
        sym = st.selectbox("Símbolo", symbols)
        times = query("SELECT available_at FROM read_parquet(?) WHERE symbol=? AND available_at>=? "
                      "AND available_at<? ORDER BY available_at", [str(snapshot), sym, start, start + 86400000])
        if times.empty:
            st.info("Sin snapshots para este activo y día.")
            return
        cutoff = st.select_slider("Instante de decisión UTC", times.available_at.tolist(),
                                  format_func=lambda t: pd.to_datetime(t, unit="ms", utc=True).strftime("%H:%M"))
        history = query("""SELECT available_at,symbol,rank,rank_pct,panel_n,quote60,ret15,ret60,
                        vol15,vol60,er15,rvol15,imb15,accel60,breadth,dispersion,btc_ret60,new_top10,persist_top10
                        FROM read_parquet(?) WHERE symbol=? AND available_at BETWEEN ? AND ?
                        ORDER BY available_at DESC""", [str(snapshot), sym, start, int(cutoff)])
        st.caption("Snapshots disponibles hasta el instante seleccionado, con la decisión más reciente primero.")
        table(utc(history))
        return
    h = st.radio("Horizonte (min)", [15, 60], horizontal=True)
    ep = st.radio("Objetivo", ["range_pct", "signed_ret"], horizontal=True,
                  format_func=lambda x: "Rango futuro (%)" if x == "range_pct" else "Retorno alineado al impulso previo (%)")
    if mode == "Inspector":
        observations = source / "observations"
        if not observations.is_dir():
            st.warning("Observaciones forward pendientes.")
            return
        day = select_day()
        sym = st.selectbox("Símbolo", symbols)
        partition = observations / f"day={day}" / f"horizon={h}"
        if not list(partition.glob("*.parquet")):
            st.info("Sin partición para este día y horizonte.")
            return
        q = query("""SELECT available_at,label_available_at,rank,rank_pct,ret15,vol15,range_pct,signed_ret
                  FROM read_parquet(?) WHERE symbol=? ORDER BY available_at""", [str(partition / "*.parquet"), sym])
        st.caption("Resultados retrospectivos. Cada objetivo se conoce en label_available_at (UTC).")
        if q.empty:
            st.info("Sin observaciones para este activo y día.")
            return
        table(utc(q))
        st.subheader("Distribución del objetivo · activo y día seleccionados")
        histogram(q, ep, "Objetivo (%)")
        return

    def selected(name):
        df = load(out, name)
        return df[df.horizon.eq(h) & df.endpoint.eq(ep)]

    if mode == "Modelos":
        df = selected("incremental")
        st.caption("Ridge ajustado en exploración. Menor MAE indica menor error absoluto medio.")
        st.altair_chart(alt.Chart(df).mark_bar().encode(
            x="model:N", xOffset="split:N", y=alt.Y("mae:Q", title="MAE (%)"), color="split:N"),
            width="stretch")
        table(df)
        extra = "robust_" + ("panel" if cohort == "results" else cohort) + "_mae_bootstrap"
        if (source / (extra + ".csv")).exists():
            st.subheader("Robustez · diferencia de MAE en diciembre")
            st.caption("Flow menos precio y volatilidad. Un valor negativo favorece Flow. IC descriptivo de tres días por bloque.")
            r = load(source, extra)
            table(r[r.horizon.eq(h) & r.endpoint.eq(ep)])
        models = source / "frozen_models.json"
        if models.is_file():
            st.download_button("Descargar modelos congelados", models.read_bytes(), "frozen_models.json")
        return
    if mode == "Estabilidad":
        st.subheader("Flow quintil superior · controles por semana y activo")
        period = st.radio("Período", PERIODS, index=2, horizontal=True)
        weeks = selected("weekly")
        st.altair_chart(alt.Chart(weeks[weeks.split.eq(period)]).mark_bar().encode(
            x=alt.X("week:O", title="Semana"), y=alt.Y("delta:Q", title="Diferencia (pp)")), width="stretch")
        st.caption("Control dentro del mismo activo. coverage indica la proporción tratada con control comparable.")
        table(selected("within_asset"))
        assets = selected("assets")
        assets = assets[assets.split.eq(period)].sort_values("delta")
        histogram(assets, "delta", "Diferencia intraactivo (pp)")
        table(assets)
        if period == "forward" and ep == "range_pct":
            for suffix, title in [("extremes","Rangos extremos"),("concentration_sensitivity","Concentración"),("dependence","Controles temporales"),("phase60","Fases sin solapamiento a 60m")]:
                key = "robust_" + ("panel" if cohort == "results" else cohort) + "_" + suffix
                if (source / (key+".csv")).exists() and (h==60 or suffix!="phase60"):
                    with st.expander("Robustez adicional · " + title):
                        extra = load(source, key)
                        table(extra[extra.horizon.eq(h)] if "horizon" in extra else extra)
        return
    m = selected("matched")
    conditions = m.condition.unique().tolist()
    condition = st.selectbox("Condición congelada", conditions, index=conditions.index(FLOW))
    x = m[m.condition.eq(condition)]
    st.subheader("Diferencia frente a controles comparables")
    st.caption("Día UTC × volatilidad y retorno absoluto previo. IC 95% por bloques de 3 días, "
               "20.000 réplicas. Holm sobre 64 contrastes por período.")
    chart = alt.Chart(x).encode(x=alt.X("split:N", sort=PERIODS, title="Período"))
    bars = chart.mark_bar().encode(y=alt.Y("delta:Q", title="Diferencia (pp)"), color="split:N")
    limits = chart.mark_rule().encode(y="lo:Q", y2="hi:Q")
    st.altair_chart(bars + limits, width="stretch")
    table(x)
    with st.expander("Comparación transversal de diciembre"):
        rows = []
        for caption, code in list(COHORTS.items()) + [("Panel con ranking completo", "panel_full")]:
            if (ROOT / code / "matched.csv").exists():
                df = load(ROOT / code, "matched")
                rows.append(df[df.split.eq("forward") & df.condition.eq(condition) & df.horizon.eq(h) & df.endpoint.eq(ep)].assign(universo=caption))
        if rows:
            table(pd.concat(rows)[["universo","delta","lo","hi","p_holm","coverage","n_matched"]])
    with st.expander("Las 16 condiciones de diciembre"):
        table(m[m.split.eq("forward")])
    st.subheader("Baseline y condición")
    summary = load(out, "conditional")
    table(summary[summary.horizon.eq(h) & summary.condition.isin(["Baseline", condition])])


def histogram(df, field, title):
    st.altair_chart(alt.Chart(df).mark_bar().encode(
        x=alt.X(field + ":Q", bin=True, title=title), y=alt.Y("count()", title="Frecuencia")),
        width="stretch")


def select_day():
    return st.selectbox("Día UTC", pd.date_range("2026-12-01", "2026-12-28").strftime("%Y-%m-%d"))


render()
