"""Read-only Streamlit workbench. Heavy research runs from CLI, not dashboard thread."""
import shlex
import hashlib
from pathlib import Path
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from engine.live.data import quant_features_lux_horizontal_v34 as v

def utc(t):return pd.to_datetime(t,unit='ms',utc=True)
def name(i):return f"{i['side']} | {utc(i['start_ms']):%d/%m/%Y} – {utc(i['end_ms']):%d/%m/%Y} (fin excl.) | {i['path'].name}"
def download(st,label,f,n):st.download_button(label,f.to_csv(index=False).encode(),n,mime='text/csv')
def showrank(st,d,metrics,tag):
    if d.empty:st.info('No hay configuraciones para esta selección.');return
    sort=st.selectbox('Ordenar por',list(metrics),key='v34_sort_'+tag)
    ranked=d[d.complete].sort_values(['side',metrics[sort]],ascending=[True,sort=='Dispersión temporal'],na_position='last')
    st.caption(f'{len(ranked):,} configuraciones comparables dentro de cada dirección; {len(d)-len(ranked):,} incompletas o sin operaciones. No es validación fuera de muestra.')
    st.dataframe(ranked,use_container_width=True);download(st,'Exportar ranking completo',d,'lux_v34_ranking_'+tag+'.csv')

def render_lux_v34(st,root):
    root=Path(root).parent
    st.subheader('Universal Quant LUX V3.4A · Multi-Period Research')
    st.caption('Offline · LONG/SHORT · UTC · selección causal · sin órdenes ni modificación de padres. Fin de período exclusivo.')
    items=v.catalog(root)
    if not items:st.info('No se encontraron corridas COMPLETE de V3.2 o SHORT V1.');return
    direction=st.radio('Dirección',['LONG','SHORT','Ambas'],horizontal=True,index=2,key='v34_direction')
    choices=[i for i in items if direction=='Ambas' or i['side']==direction];periods=sorted(set((i['start_ms'],i['end_ms']) for i in choices))
    # Default longest non-overlapping intervals, with explicit per-run selection.
    default=[]
    for i in sorted(choices,key=lambda x:(-(x['end_ms']-x['start_ms']),x['start_ms'],x['path'].name)):
        if not any(j['side']==i['side'] and j['start_ms']<i['end_ms'] and i['start_ms']<j['end_ms'] for j in default):default.append(i)
    byname={str(i['path']):i for i in choices};paths=st.multiselect('Corridas / períodos históricos',list(byname),default=[str(i['path']) for i in default],format_func=lambda p:name(byname[p]),key='v34_paths_'+direction)
    sel=[byname[p] for p in paths]
    if not sel:st.info('Seleccioná períodos.');return
    try:v.assert_periods(sel)
    except ValueError as e:st.error(str(e));return
    expected={s:[i['path'].name for i in sel if i['side']==s] for s in v.RULES};intervals=sorted(set((i['start_ms'],i['end_ms']) for i in sel));merged=[]
    for a,b in intervals:
        if merged and a<=merged[-1][1]:merged[-1][1]=max(merged[-1][1],b)
        else:merged.append([a,b])
    days=sum((b-a)/86400000 for a,b in merged);c=st.columns(4);c[0].metric('Días disponibles (unión)',f'{days:g}');c[1].metric('Activaciones',f'{sum(i["events"] for i in sel):,}');c[2].metric('Familias disponibles',sum(len(v.RULES[s]) for s in v.RULES if expected[s]));c[3].metric('Corridas',len(sel))
    st.dataframe(pd.DataFrame([dict(dirección=i['side'],corrida=i['path'].name,inicio=utc(i['start_ms']),fin_exclusivo=utc(i['end_ms']),días=(i['end_ms']-i['start_ms'])/86400000,símbolos=i['symbols'],activaciones=i['events']) for i in sel]),use_container_width=True)
    for s in v.RULES:
        if direction in (s,'Ambas'):
            missing=[(a,b) for a,b in intervals if not any(i['side']==s and (i['start_ms'],i['end_ms'])==(a,b) for i in sel)]
            if missing:st.warning(f'{s}: faltan corridas para '+', '.join(f'{utc(a):%d/%m}–{utc(b):%d/%m}' for a,b in missing)+'. No se comparan como si tuvieran igual cobertura.')
    # Planned full months remain visible even before their histories exist.
    with st.expander('Objetivo 91 días · cobertura real de septiembre a noviembre 2026',expanded=True):
        coverage=[]
        for mo in ['2026-09','2026-10','2026-11']:
            a=int(pd.Timestamp(mo+'-01',tz='UTC').timestamp()*1000);b=int((pd.Timestamp(mo+'-01',tz='UTC')+pd.offsets.MonthBegin(1)).timestamp()*1000)
            row={'mes':mo,'objetivo_días':(b-a)//86400000}
            for s in v.RULES:
                row[s+'_días']=sum(max(0,min(b,i['end_ms'])-max(a,i['start_ms']))/86400000 for i in sel if i['side']==s)
            coverage.append(row)
        st.dataframe(pd.DataFrame(coverage),use_container_width=True);st.caption('La selección opera sobre corridas reales completas, no crea fechas inexistentes. Una corrida de 91 días es indivisible en V3.4A; desglose mensual continuo pendiente.')
    comparable={s:len({i['universe'] for i in sel if i['side']==s})<=1 for s in v.RULES}
    if not all(comparable.values()):st.warning('Universos distintos entre períodos: se muestran, pero no se ordenan como comparables.')
    pop=st.radio('Población',['UNSEEN_SYMBOLS','ALL'],horizontal=True,key='v34_pop');cd=st.selectbox('Cooldown por símbolo (min; -1=episodio)',[-1,0,60,120,240],index=3,key='v34_cd')
    rules={s:st.multiselect('Hipótesis '+s,list(v.RULES[s]),default=list(v.RULES[s]),key='v34_rules_'+s) for s in v.RULES if expected[s]}
    def filtered(f):return f[(f.population==pop)&(f.cooldown_min==cd)&f.apply(lambda r:r.rule in rules.get(r.side,[]),axis=1)].copy()
    tab1,tab2,tab3,tab4=st.tabs(['Time Exit histórico','Matriz TP/SL','Cartera 1m','Cobertura 1m / próximos pasos'])
    with tab1:
        st.caption('Resultados oficiales por cierre temporal sin TP/SL. Media ponderada por oportunidades; no se promedian porcentajes mensuales. Cooldown se aplica por corrida, no atraviesa límites.')
        try:
            parts=[v.screen_rows(root,i['path']) for i in sel];q=filtered(pd.concat(parts,ignore_index=True));h=st.selectbox('Time Exit (min)',list(v.v3.HORIZONS),index=1,key='v34_screen_h');q=q[q.horizon_min==h]
            if q.empty:st.info('No hay SCREEN para esta población y período. Generá V33 screen para los padres LONG.');
            else:
                d=v.aggregate(q,v.KEY+['fee_bps','slip_bps'],expected);d['complete'] &= d.side.map(comparable)
                showrank(st,d,{'Peor período':'worst_period_pct','Media por oportunidad':'mean_pct','Aciertos':'positive_pct','Frecuencia (n)':'evaluable','Dispersión temporal':'stability_std_pct','Períodos positivos':'positive_periods'},'screen');st.write('Desglose por período');st.dataframe(q,use_container_width=True)
                download(st,'Exportar desglose temporal',q,'lux_v34_time_exit.csv')
        except (ValueError,OSError,KeyError) as e:st.error(str(e))
    with tab2:
        st.caption('Cooldown por corrida aplicado a la señal confirmada antes de buscar retest. Matriz 20×20; orden conservador SL primero si ambos niveles se tocan en la misma vela, apertura adversa en gaps. No es rentabilidad de cartera. Funding no incluido.')
        res=st.radio('Resolución de ejecución',['30m exploratoria','1m simulada'],horizontal=True,key='v34_res');resolution=1 if res.startswith('1m') else 30
        mode=st.radio('Entrada',['CONFIRM','RETEST','EARLY'],horizontal=True,key='v34_mode')
        if mode=='EARLY':st.warning('EARLY no implementado en V3.4A: requiere universo causal independiente y no puede heredar filtros del cierre 30m.')
        if resolution==30 and mode=='RETEST':st.warning('RETEST requiere datos 1m validados.')
        fee=st.number_input('Comisión por lado (bps)',min_value=0.,max_value=100.,value=4.,step=.5,key='v34_fee');slip=st.number_input('Slippage por lado (bps)',min_value=0.,max_value=100.,value=1.,step=.5,key='v34_slip');stress=st.number_input('Slippage adicional por lado, escenario estrés (bps)',min_value=0.,max_value=100.,value=10.,step=.5,key='v34_stress')
        hs=list(v.HORIZONS if resolution==1 else v.v3.HORIZONS);h=st.selectbox('Time Exit matriz (min)',hs,index=hs.index(120),key='v34_mh_'+str(resolution));tp=st.selectbox('TP % de referencia',list(v.GRID),index=18,key='v34_tp');sl=st.selectbox('SL % de pérdida de referencia',list(v.GRID),index=16,key='v34_sl')
        candidates=v.matrix_catalog(root,sel);options={str(p): (p,m,i) for p,m,i in candidates if (m['resolution_min'],m['mode'],m['population'],m['cooldown'],m['fee_bps'],m['slip_bps'],m['stress_slip_bps'])==(resolution,mode,pop,cd,fee,slip,stress) and h in m['horizons']}
        mp=st.multiselect('Matrices finalizadas para estos parámetros',list(options),default=list(options),format_func=lambda x:Path(x).name,key='v34_matrices_'+str(resolution)+mode)
        try:
            rows=[]
            for x in mp:
                p,m,i=options[x];rows.append(v.checked(p,m,'matrix.csv').assign(period=i['path'].name))
            if rows:
                q=filtered(pd.concat(rows,ignore_index=True));q=q[q.horizon_min==h];d=v.aggregate(q,v.MKEY,expected);d['complete'] &= d.side.map(comparable)
                showrank(st,d,{'Peor período':'worst_period_pct','Media por oportunidad':'mean_pct','Profit Factor por oportunidad':'profit_factor','Estrés de costes':'stress_mean_pct','Frecuencia (n)':'evaluable','Dispersión temporal':'stability_std_pct','Períodos positivos':'positive_periods'},'matrix')
                if not d.empty:
                    k=st.selectbox('Familia para mapa TP/SL',sorted(set(zip(d.side,d.rule))),format_func=lambda x:' · '.join(x),key='v34_heat');z=d[(d.side==k[0])&(d.rule==k[1])&d.complete];pivot=z.pivot(index='sl_pct',columns='tp_pct',values='mean_pct');fig=go.Figure(go.Heatmap(x=pivot.columns,y=pivot.index,z=pivot.values,colorscale='RdYlGn',zmid=0,colorbar=dict(title='Media %')));fig.update_layout(xaxis_title='TP %',yaxis_title='SL % (magnitud)',height=420);st.plotly_chart(fig,use_container_width=True);st.dataframe(q[(q.side==k[0])&(q.rule==k[1])&(q.tp_pct==tp)&(q.sl_pct==sl)],use_container_width=True)
            else:st.info('Todavía no hay matrices compatibles. Los comandos siguientes generan resultados reales en una terminal aparte.')
        except (ValueError,OSError,KeyError) as e:st.error(str(e))
        st.write('Generar investigación offline');st.caption('No se lanza un proceso desde Streamlit. Usá una carpeta de salida nueva para cada configuración. El padre no se modifica.')
        if mode=='CONFIRM' or (mode=='RETEST' and resolution==1):
            for i in sel:
                rs=rules.get(i['side'],[])
                if not rs:continue
                opts=['nice','-n','19','ionice','-c','3','python','-m','engine.live.data.quant_features_lux_horizontal_v34','--run',str(i['path']),'--out',str(root/('lux_v34_'+i['path'].name+'_'+str(resolution)+'m_'+mode.lower()+'_'+pop.lower()+'_'+str(cd)+'_h'+str(h)+'_tp'+str(tp)+'_sl'+str(sl)+'_f'+str(fee)+'_s'+str(slip)+'_stress'+str(stress)+'_'+hashlib.sha256('|'.join(rs).encode()).hexdigest()[:8])),'--rules',*rs,'--population',pop,'--cooldown',str(cd),'--mode',mode,'--ref-h',str(h),'--tp',str(tp),'--sl',str(sl),'--fee',str(fee),'--slip',str(slip),'--stress',str(stress)]
                if resolution==1:
                    matching=[]
                    parent_sha=i['manifest_sha'] if i['side']=='LONG' else v.manifest(i['path'])['plan']['parent_sha256']
                    for p in root.glob('*'):
                        try:m=v.manifest(p)
                        except (OSError,ValueError):continue
                        if m.get('kind')=='MINUTES' and m.get('phase')=='COMPLETE' and m.get('plan',{}).get('parent_sha256')==parent_sha:matching.append(str(p))
                    if not matching:st.warning(name(i)+': falta preparación 1m COMPLETE.');continue
                    prep=st.selectbox('Preparación 1m (el motor verifica cobertura de las reglas)',matching,key='v34_prep_'+str(i['path']));opts+=['--prepared',prep]
                st.code(shlex.join(opts),language='bash')
    with tab3:
        st.caption('Cartera de referencia: sólo matrices 1m COMPLETE y sus trades individuales verificados. 1×, capital dividido por slots, un símbolo activo como máximo, ranking causal por volumen al cierre de señal, empate por símbolo. Equity contable, no mark-to-market. Funding histórico no incluido.')
        capital=st.number_input('Capital inicial (USDT)',min_value=1.,value=10000.,step=100.,key='v34_capital');slots=st.slider('Slots simultáneos',1,10,3,key='v34_slots');compound=st.checkbox('Reinvertir resultados (capital contable dinámico)',True,key='v34_compound');extra=st.number_input('Coste adicional fijo por trade (bps, estrés; no funding real)',min_value=0.,value=0.,step=1.,key='v34_extra')
        chosen=[];valid=True
        for s in v.RULES:
            if not expected[s]:continue
            rchoices=rules.get(s,[])
            if not rchoices:continue
            rule=st.selectbox('Estrategia cartera '+s,['No incluir']+rchoices,key='v34_pf_rule_'+s)
            if rule=='No incluir':continue
            for i in [x for x in sel if x['side']==s]:
                opts=[(p,m) for p,m,j in candidates if j['manifest_sha']==i['manifest_sha'] and m['resolution_min']==1 and rule in m['rules'] and m['population']==pop and m['cooldown']==cd]
                if not opts:st.warning(f'{i["path"].name}: no hay trades 1m para {rule}.');valid=False;continue
                idx=st.selectbox('Evaluación '+i['path'].name,list(range(len(opts))),format_func=lambda z:f"{opts[z][0].name} · {opts[z][1]['mode']} · TP {opts[z][1]['tp']} SL {opts[z][1]['sl']} TE {opts[z][1]['ref_h']}",key='v34_pf_'+str(i['path']));p,m=opts[idx];chosen.append((p,m,i,rule))
        if not chosen:st.info('Seleccioná una estrategia por dirección cuando existan trades 1m.');
        if valid and chosen and st.checkbox('Mostrar simulación de cartera y comparar 1–10 slots',False,key='v34_pf_run'):
            try:
                trades=v.portfolio_inputs(chosen,intervals);res=[v.portfolio(trades,k,capital,compound,extra) for k in range(1,11)];summary=pd.DataFrame([r[0] for r in res]);m,t,o,l=res[slots-1];sort=st.selectbox('Ranking de slots',['return_pct','profit_factor','book_drawdown_pct','executed'],key='v34_sort_slots');st.dataframe(summary.sort_values(sort,ascending=False),use_container_width=True);st.metric('Retorno neto cartera (sin funding)',f"{m['return_pct']:.3f}%");st.metric('Drawdown contable',f"{m['book_drawdown_pct']:.3f}%")
                if len(l):
                    ll=l.assign(utc=utc(l.time_ms));eq=ll.groupby('utc').equity_book.last();eq=pd.concat([pd.Series([capital],index=[utc(min(a for a,b in intervals))]),eq]);st.line_chart(eq);st.caption('Resultados realizados por fecha de salida; incluye la cola POST. No equivale a drawdown flotante.');monthly=ll.assign(mes=ll.utc.dt.strftime('%Y-%m')).groupby('mes').agg(equity_final=('equity_book','last'),pnl=('pnl','sum'),operaciones=('pnl','size'));monthly['retorno_pct']=100*monthly.pnl/(monthly.equity_final-monthly.pnl);st.dataframe(monthly,use_container_width=True)
                st.write('Ejecutadas');st.dataframe(t,use_container_width=True);st.write('Omitidas por restricciones');st.dataframe(o,use_container_width=True);download(st,'Exportar ejecutadas',t,'v34_trades.csv');download(st,'Exportar omitidas',o,'v34_omitted.csv');download(st,'Exportar equity',l,'v34_equity.csv')
            except (ValueError,OSError,KeyError) as e:st.error(str(e))
    with tab4:
        st.caption('Checkpoints de V3.3.3: sólo lectura. La cuarentena no se incorpora como datos validados.')
        for p in sorted(root.glob('*')):
            if not (p/'plan.json').is_file() or not (p/'coverage.json').is_file():continue
            try:
                import json
                plan=json.loads((p/'plan.json').read_text());cov=json.loads((p/'coverage.json').read_text())
                if 'reconciliation_policy' not in plan:continue
                st.write(p.name);st.write(dict(solicitados=cov.get('requested',len(plan['symbols'])),validados=len(cov.get('records',[])),cuarentena=len(cov.get('quarantined',[])),pendientes=len(cov.get('pending',[])),estado=cov.get('phase','CHECKPOINT')))
            except (ValueError,OSError,KeyError):continue
        st.info('Pendientes V3.4B+: EARLY independiente para ambas direcciones, matriz de cartera para cada TP/SL/TE, funding histórico, equity mark-to-market y ampliación real a meses completos. No se muestran resultados ficticios.')
