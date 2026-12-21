"""Panel de Market Flow V2. Ejecutar con streamlit run dashboard/market_flow_v2_view.py."""
from pathlib import Path
import sys
import os, json, sqlite3
from contextlib import closing

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REPORT = ROOT / "reports" / "market_flow_v2" / "summary.csv"


@st.cache_data(ttl=60, show_spinner=False)
def _panel():
    from research.market_flow_v2.live import load_panel
    return load_panel()


def _context(ts):
    path = os.getenv("MARKET_FLOW_V2_INTELLIGENCE_DB")
    if not path or not Path(path).is_file():
        return "N/D"
    end = min(pd.Timestamp.now(tz="UTC"), ts + pd.Timedelta(minutes=5)).value//10**6
    t = ts.value//10**6
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)) as db:
            row=db.execute("SELECT payload FROM regime WHERE close_ms=? AND observed_ms<=? ORDER BY observed_ms DESC LIMIT 1",(t,end)).fetchone()
        return json.loads(row[0])["global"]["state"] if row else "N/D"
    except (sqlite3.Error, KeyError, ValueError, TypeError):
        return "N/D"


def _native():
    from dashboard.services.market_flow_dashboard_service import MarketFlowDashboardService
    import redis
    url=os.getenv("MARKET_FLOW_V2_REDIS_URL")
    client=redis.Redis.from_url(url,decode_responses=True,socket_connect_timeout=1,socket_timeout=3) if url else redis.Redis(
        host=os.getenv("REDIS_HOST","127.0.0.1"),port=int(os.getenv("REDIS_PORT","6379")),
        db=int(os.getenv("REDIS_DB","0")),decode_responses=True,socket_connect_timeout=1,socket_timeout=3)
    svc=MarketFlowDashboardService(redis_client=client)
    for column,tf in zip(st.columns(2),["1h","4h"]):
        with column:
            st.subheader("Cierre nativo · "+tf)
            snap=svc.get_snapshot(tf)
            if not snap:
                st.info("Sin snapshot V1 válido")
                continue
            frame=svc.build_symbol_table(snap)
            st.caption(str(pd.to_datetime(snap["market_flow_close_timestamp"],unit="ms",utc=True)))
            if not frame.empty:
                st.dataframe(frame[["symbol","return_pct_"+tf,"relative_volume_"+tf,"flow_group"]].head(20),
                             use_container_width=True,hide_index=True)


def _results():
    st.caption("Observaciones long superpuestas cada 15 min · 12/16 pb por vuelta · sin funding. Los resultados no constituyen una cartera.")
    for file,title in [("lux","F10 · Activaciones LUX"),("robustness","Sensibilidad"),("paired","Controles por día"),("daily","Días")]:
        path=REPORT.with_name(file+".csv")
        if path.is_file():
            with st.expander(title):
                st.dataframe(pd.read_csv(path),hide_index=True,use_container_width=True)

    if not REPORT.is_file():
        st.info("Todavía no hay resultados del estudio.")
        return
    try:
        results = pd.read_csv(REPORT)
    except (OSError, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        st.error(f"No se pudo leer el resumen del estudio. {exc}")
        return
    for col, label in (("question", "Pregunta"), ("split", "Muestra"), ("horizon", "Horizonte")):
        if col in results:
            choices = st.multiselect(label, results[col].dropna().unique())
            if choices:
                results = results.loc[results[col].isin(choices)]
    st.dataframe(results.rename(columns={
        "question": "Pregunta", "cohort": "Cohorte", "horizon": "Horizonte",
        "n": "Observaciones", "days": "Días", "gross_bps": "Bruto (pb)",
        "net_bps": "Neto (pb)", "stress_bps": "Estrés (pb)",
        "positive_pct": "Positivos (%)", "excess_bps": "Exceso (pb)", "split": "Muestra",
    }), hide_index=True, use_container_width=True)


def render_market_flow_v2():
    st.header("Market Flow V2")
    mode = st.radio("Vista", VIEWS, horizontal=True, key="mfv2_view")
    if mode == "V1 nativo":
        try:
            _native()
        except Exception as exc:
            st.warning(f"V1 no disponible · {type(exc).__name__}")
        return
    if mode == "Resultados":
        _results()
        return
    try:
        frame = _panel()
    except Exception as exc:
        st.error(f"No se pudo cargar el panel. {exc}")
        return
    if frame.empty:
        st.info("No hay observaciones disponibles.")
        return
    _show(frame, mode)


def _explorer(frame, ts, symbol):
    chosen = st.selectbox("Ticker", sorted(frame[symbol].dropna().unique()))
    history = frame.loc[frame[symbol].eq(chosen)].sort_values(ts)
    metrics = history.select_dtypes("number").columns.tolist()
    if metrics:
        metric = st.selectbox("Serie histórica", metrics)
        st.line_chart(history.set_index(ts)[metric])
    st.dataframe(history.iloc[::-1], hide_index=True, use_container_width=True)


def _snapshot(frame, ts):
    dates = sorted(frame[ts].dropna().unique(), reverse=True)
    if not dates:
        st.info("No hay cierres válidos.")
        return frame.iloc[0:0]
    selected = st.selectbox("Cierre UTC", dates, format_func=str)
    return frame.loc[frame[ts].eq(selected)].copy()


VIEWS = ("Líderes", "Universo", "V1 nativo", "Emergentes", "Aceleración", "Persistentes", "Agotamiento",
         "Bajistas", "Historial por ticker", "Resultados")

LABELS = {
    "symbol": "Ticker", "rank_1h": "Puesto 1 h", "rank_4h": "Puesto 4 h",
    "rank_15m": "Puesto 15 min", "rank_flow": "Puesto de flujo",
    "score": "Puntuación", "state": "Estado", "ret_1h": "Retorno 1 h (%)",
    "ret_4h": "Retorno 4 h (%)", "acceleration": "Aceleración (×)",
    "top_minutes": "Minutos en top 10", "rank_gain": "Puestos ganados",
    "rvol_1h": "Volumen relativo 1 h", "rvol_4h": "Volumen relativo 4 h",
    "share_pct": "Cuota 1 h (%)", "share_change": "Cambio de cuota (pp)",
    "delta_pct": "Agresión 15 min (%)", "oi_change": "Cambio de OI 1 h (%)",
    "trades_1h":"Trades 1 h", "cvd_1h":"Delta acumulado 1 h", "acc_5m":"Aceleración 5m", "acc_1h":"Aceleración 1h",
    "quote_1h": "Volumen cotizado 1 h", "efficiency": "Eficiencia",
}


def _show(frame, mode):
    st.caption(f"Fuente · {frame.attrs.get('source', 'Sin identificar')}")
    if mode == "Historial por ticker":
        _explorer(frame, "ts", "symbol")
        return
    snapshot = _snapshot(frame, "ts")
    if snapshot.empty:
        return
    row = snapshot.iloc[0]
    stamp = row.ts
    hist = "Histórico" in frame.attrs.get("source","")
    if hist or pd.Timestamp.now(tz="UTC")-stamp > pd.Timedelta(minutes=10):
        st.warning("Consulta histórica o demorada · no usar como lectura en vivo.")
    st.caption("Buenos Aires · "+str(stamp.tz_convert("America/Argentina/Buenos_Aires"))+
               " · Ventanas móviles de 5 min. Para los cierres originales abrí V1 nativo.")
    cards=st.columns(5)
    both=(snapshot.rank_1h<=10)&(snapshot.rank_4h<=10)
    cards[0].metric("Top 10 en 1 h y 4 h",int(both.sum()))
    cards[1].metric("Símbolos válidos",snapshot.rank_flow.count())
    cards[2].metric("Breadth 1 h",f"{row.breadth:.1f}%" if pd.notna(row.breadth) else "N/D")
    cards[3].metric("BTC 1 h",f"{row.btc_1h:+.2f}%" if pd.notna(row.btc_1h) else "N/D")
    cards[4].metric("Régimen V1.3",_context(stamp))
    missing=[label for col,label in [("rvol_1h","RVOL 1 h"),("rvol_4h","RVOL 4 h"),("delta_pct","delta"),("oi_change","OI")] if snapshot[col].isna().all()]
    if missing:
        st.caption("Sin datos de "+", ".join(missing)+". El score usa percentil neutro para componentes ausentes. OI se analiza por separado.")
    if mode=="Líderes":
        st.write("**Coincidencias 1 h y 4 h** · "+"  ·  ".join(snapshot.loc[both].sort_values("rank_1h").symbol.astype(str)))
    a, b, c = st.columns(3)
    ranking = a.selectbox("Orden del ranking", ("rank_1h", "rank_4h", "rank_15m", "rank_flow"),
                          format_func=LABELS.get)
    states = b.multiselect("Estados", sorted(snapshot.state.dropna().unique()))
    min_volume = c.number_input("Volumen cotizado mínimo 1 h", min_value=0.0)
    if states:
        snapshot = snapshot.loc[snapshot.state.isin(states)]
    if min_volume:
        snapshot = snapshot.loc[snapshot.quote_1h.ge(min_volume)]
    if mode == "Líderes":
        limit=st.select_slider("Primeros puestos",options=[5,10,20,50],value=10)
        snapshot = snapshot.loc[snapshot[ranking].le(limit)]
    elif mode == "Emergentes":
        snapshot = snapshot.loc[snapshot.state.eq("Emerging")]
    elif mode == "Aceleración":
        snapshot = snapshot.loc[snapshot.acceleration.gt(1)]
    elif mode == "Persistentes":
        snapshot = snapshot.loc[snapshot.top_minutes.ge(30)]
    elif mode == "Agotamiento":
        snapshot = snapshot.loc[snapshot.state.eq("Exhaustion")]
    elif mode == "Bajistas":
        snapshot = snapshot.loc[snapshot.ret_1h.lt(0) & snapshot.rvol_1h.ge(1)]
    if snapshot.empty:
        st.info("Ningún ticker coincide con los filtros en este cierre.")
        return
    search=st.text_input("Buscar símbolo").strip().upper()
    if search:
        snapshot=snapshot[snapshot.symbol.str.contains(search,regex=False)]
    if mode=="Aceleración":
        snapshot=snapshot.sort_values("acceleration",ascending=False)
    elif mode=="Bajistas":
        snapshot=snapshot.sort_values("ret_1h")
    else:
        snapshot=snapshot.sort_values([ranking,"symbol"])
    columns = ["symbol", ranking] + [col for col in LABELS if col not in ("symbol", ranking)]
    st.dataframe(snapshot[columns].rename(columns=LABELS),
                 hide_index=True, use_container_width=True)


    st.download_button("Exportar selección",snapshot.to_csv(index=False).encode(),"flow.csv","text/csv")


if __name__ == "__main__":
    st.set_page_config(page_title="Market Flow V2", layout="wide")
    render_market_flow_v2()
