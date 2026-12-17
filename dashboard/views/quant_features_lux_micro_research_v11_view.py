"""Read-only research result inspector inside LUX Micro."""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data.quant_features_lux_micro_research_v11 import VERSION

STAGES={"CONTACT":"Contacto inicial (rebote/rechazo)","DEFENSE":"Defensa",
        "BREAK":"Ruptura","SWEEP":"Barrida","RETEST_TOUCH":"Retest · toque",
        "RETEST_DEFEND":"Retest defendido","RETEST_CONFIRM":"Retest · confirmación",
        "RETEST_SWEEP_RECLAIM":"Retest · barrida y recuperación"}
FILTERS={"ABS_EFFORT":"Esfuerzo opuesto y poco avance","DELTA_CONTRAST":"Agresión opuesta con precio resistente",
         "MOMENTUM":"Agresión y avance en dirección prevista"}
PERIODS={"DEV":"15–21 nov · descubrimiento","CHECK":"22–29 nov · comprobación","ALL_PURGED":"15–29 nov · unión purgada"}
COHORTS=("price","matched","pass","fail")
COHORT_LABELS=("Estructura (todos)","Estructura (flujo evaluable)","Cumple filtro","No cumple filtro")
COLORS=("#8998ae","#83aaf2","#39c29a","#e47b87")


def fmt(x,dec=2,suffix=""):
    if not np.isfinite(x):return "—"
    return f"{x:,.{dec}f}{suffix}"


def chart(row):
    available=[i for i,k in enumerate(COHORTS) if row[k+"_n"]>0]
    fig=go.Figure(go.Bar(x=[COHORT_LABELS[i] for i in available],
        y=[100*row[COHORTS[i]+"_mean"] for i in available],
        marker_color=[COLORS[i] for i in available],
        text=[f"{100*row[COHORTS[i]+'_mean']:+.1f} bps" for i in available],textposition="outside",
        customdata=[row[COHORTS[i]+"_n"] for i in available],
        hovertemplate="%{x}<br>%{y:.2f} bps netos<br>n=%{customdata}<extra></extra>"))
    fig.add_hline(y=0,line_color="#a6acb8",line_width=1)
    fig.update_layout(template="plotly_dark",height=330,margin=dict(l=10,r=15,t=20,b=15),
        yaxis_title="Media neta por oportunidad (bps)",showlegend=False)
    return fig


def render_micro_research_v11(st,folder):
    folder=Path(folder)
    st.subheader("Investigación · estructura y agresión")
    st.caption("BTCUSDT · horizontales 5m congelados. Comparación a igual tiempo de decisión y cobertura; no ejecución real.")
    root=folder/"research_v11"
    source=st.radio("Fuente auditada",["local","prior"],format_func=lambda x:{"local":"aggTrades reconstruidos 1m","prior":"V151 STRICT previo · 5m"}[x],horizontal=True,key="mfr11_source")
    base=root/source
    if not (base/"latest.json").exists():
        st.info("Todavía no hay corrida para esta fuente. Seleccioná el flujo previo o ejecutá la reconstrucción y el módulo de investigación. Los resultados históricos no se mezclan.")
        st.code("python -u -m engine.live.data.quant_features_lux_micro_research_v11 --source "+source,language="bash")
        return
    @st.cache_data(show_spinner=False,max_entries=12)
    def read(path,digest):
        if v.sha(path)!=digest:raise ValueError("Hash mismatch: "+path)
        return pd.read_csv(path)
    try:
        run=json.loads((base/"latest.json").read_text())["run"]
        if not re.fullmatch(r"[0-9a-f]{16}",run):raise ValueError("Invalid run id")
        target=base/run
        m=json.loads((target/"manifest.json").read_text())
        if m["version"]!=VERSION or m["source"]!=source:raise ValueError("Invalid research manifest")
        atlas_hash=v.sha(folder/"atlas_manifest.json")
        if atlas_hash!=m["parents"]["atlas_sha256"]:raise ValueError("Cambió el atlas; regenerá la investigación")
        def get(n):return read(str(target/n),m["hashes"][n])
        matrix=get("matrix.csv.gz");cov=get("coverage.csv")
    except (OSError,ValueError,KeyError) as e:st.error(str(e));return
    valid=int(cov.valid.sum());required=int(cov.required.sum())
    k=st.columns(4)
    k[0].metric("Días procesados",len(cov))
    k[1].metric("Etapas de estructura",f"{m['structure_events']:,}")
    k[2].metric("Matriz",f"{m['matrix_rows']:,}")
    k[3].metric("Flujo válido",f"{valid/required:.1%}")
    st.progress(valid/required,text=f"{valid:,} / {required:,} velas auditadas ({m['flow_resolution_min']}m)")
    st.caption("15–29 nov UTC. Ventana final de 60m común; purga del POST en ambas fronteras. Muestra ya conocida: comprobación cronológica, no test ciego.")
    c=st.columns([1.5,1,1,1])
    stage=c[0].selectbox("Etapa",list(STAGES),index=list(STAGES).index("RETEST_DEFEND"),format_func=STAGES.get,key="mfr11_stage")
    q=matrix[matrix.stage.eq(stage)]
    tf=c[1].selectbox("Disparo (min)",sorted(int(x) for x in q.trigger_tf.unique()),key="mfr11_tf")
    side=c[2].selectbox("Dirección",[1,-1],format_func=lambda x:"LONG" if x==1 else "SHORT",key="mfr11_side")
    windows=sorted(int(x) for x in q[q.trigger_tf.eq(tf)].window.unique())
    window=c[3].selectbox("Flujo hasta cierre (min)",windows,key="mfr11_window")
    c=st.columns([1.6,1.15,1,1,1])
    filter_name=c[0].selectbox("Hipótesis",list(FILTERS),format_func=FILTERS.get,key="mfr11_filter")
    period=c[1].selectbox("Período",list(PERIODS),index=2,format_func=PERIODS.get,key="mfr11_period")
    horizon=c[2].selectbox("Salida temporal",[3,5,10,15,30,60],index=3,key="mfr11_horizon")
    barrier=c[3].selectbox("TP / SL (%)",[(0.,0.),(.25,.25),(.5,.25),(.5,.5)],format_func=lambda z:"Sólo tiempo" if z==(0.,0.) else f"{z[0]} / {z[1]}",key="mfr11_barrier")
    cost=c[4].selectbox("Costes",["base","stress"],format_func=lambda x:"Base (10 bps RT)" if x=="base" else "Estrés (30 bps RT)",key="mfr11_cost")
    q=q[(q.trigger_tf==tf)&(q.direction==side)&(q.window==window)&(q["filter"]==filter_name)&(q.period==period)&(q.horizon==horizon)&(q.tp==barrier[0])&(q.sl==barrier[1])&(q.cost==cost)]
    if q.empty:st.info("Sin oportunidades en esta combinación.");return
    row=q.iloc[0]
    c=st.columns(4)
    c[0].metric("Flujo evaluable",f"{int(row.matched_n)}/{int(row.price_n)}")
    c[1].metric("Cumple filtro",int(row.pass_n),delta=f"{int(row.fail_n)} no cumplen",delta_color="off")
    c[2].metric("Media neta filtrada",fmt(100*row.pass_mean,1," bps"))
    c[3].metric("Diferencia vs. no cumplen",fmt(100*row.contrast_pp,1," bps"))
    if not bool(row.enough_sample):
        st.warning("Muestra insuficiente: exige ≥20 oportunidades en cada grupo y ≥3 días activos por grupo. No interpretar la diferencia como ventaja validada.")
    elif row.pass_mean<=0:
        st.warning("La media del filtro es negativa o nula tras costes, aunque pueda superar al control.")
    else:
        st.info("Resultado descriptivo de esta combinación. No es evidencia de ventaja fuera de muestra.")
    st.plotly_chart(chart(row),use_container_width=True)
    if row.paired_days:
        st.caption(f"Días con ambos grupos: {int(row.paired_days)} · diferencia media dentro de cada día (peso igual): {100*row.paired_day_contrast_pp:+.1f} bps · {int(row.paired_day_positive)} días positivos. Diagnóstico descriptivo, no intervalo de confianza.")
    st.caption("Medias por oportunidad: pueden solaparse. El contraste principal es cumple vs. no cumple dentro de la misma cobertura; no comparar retorno de todas las estructuras con muestras distintas.")
    table=[]
    for label,k in zip(COHORT_LABELS,COHORTS):
        table.append({"Grupo":label,"Oportunidades":int(row[k+"_n"]),"Trades simulados":int(row[k+"_executed"]),
            "Media neta (bps)":round(100*row[k+"_mean"],2),"WR oportunidad (%)":round(row[k+"_wr"],2),
            "Retorno cartera (%)":round(row[k+"_portfolio"],2),"DD libro (%)":round(row[k+"_dd"],2),
            "PF cartera":round(row[k+"_pf"],2),"Días oportunidad":int(row[k+"_days"])})
    st.dataframe(pd.DataFrame(table),use_container_width=True,hide_index=True)
    st.caption("Carteras independientes a x1 con un slot, entrada al open tras 1m de demora, SL primero en vela ambigua. DD contable, sin funding ni liquidación. Costes supuestos, 4 bps comisión + 1/11 bps slippage por lado.")
    with st.expander("Ranking de descubrimiento y comprobación"):
        rank=get("ranking.csv.gz")
        only=st.checkbox("Sólo muestra suficiente en ambos períodos",True,key="mfr11_rank_suff")
        sub=rank[rank.enough_sample & rank.check_enough_sample.eq(True)] if only else rank
        rank_cols=["dev_rank","stage","trigger_tf","direction","window","filter","horizon","tp","sl","pass_n","pass_mean","contrast_pp","check_pass_n","check_pass_mean","check_contrast_pp"]
        st.dataframe(sub[rank_cols].head(30),use_container_width=True,hide_index=True)
        st.caption("Orden DEV por diferencia media vs. no cumplen, bajo estrés; CHECK se adjunta sin reordenar. Medias/diferencias en puntos porcentuales. Muchas combinaciones: no elegir automáticamente el primer puesto.")
        st.download_button("Exportar ranking completo",rank.to_csv(index=False).encode(),"lux_micro_flow_ranking.csv",key="mfr11_dl_rank")
    with st.expander("Casos y flujo al cierre"):
        events=get("events.csv.gz")
        cases=events[(events.stage==stage)&(events.trigger_tf==tf)&(events.direction==side)&(events.window==window)&events.post_evaluable].copy()
        if period!="ALL_PURGED":cases=cases[cases.period.eq(period)]
        cases["grupo"]=np.where(~cases.eligible,"No evaluable",np.where(cases[filter_name],"Cumple","No cumple"))
        choice=st.selectbox("Casos",["Cumple","No cumple","No evaluable","Todos"],key="mfr11_case_group")
        if choice!="Todos":cases=cases[cases.grupo.eq(choice)]
        cases["UTC"]=pd.to_datetime(cases.decision_ms,unit="ms",utc=True)
        baseline=get("baseline_outcomes.csv.gz")
        subset=baseline[baseline.cost.eq(cost)]
        cases=cases.merge(subset[["event_id","window","net_pct","mfe_pct","mae_pct"]],on=["event_id","window"],how="left",validate="one_to_one")
        names=["UTC","grupo","center","adverse_share","adverse_ratio","signed_move_atr","delta_quote","efficiency_bps_per_million","baseline_count","baseline_total","net_pct","mfe_pct","mae_pct"]
        st.dataframe(cases[names],use_container_width=True,hide_index=True)
        st.caption("Resultados de caso: salida sólo temporal a 15m, coste elegido; no cambian con TP/SL/horizonte del ranking. UTC y nivel permiten localizar el cierre en el atlas (las etapas de 1m se reconstruyen desde la ruptura 5m).")
        st.download_button("Exportar casos",cases.to_csv(index=False).encode(),"lux_micro_flow_cases.csv",key="mfr11_dl_cases")
    with st.expander("Cobertura y archivos"):
        st.dataframe(cov,use_container_width=True,hide_index=True)
        st.download_button("Exportar matriz completa",matrix.to_csv(index=False).encode(),"lux_micro_flow_matrix.csv",key="mfr11_dl_matrix")
