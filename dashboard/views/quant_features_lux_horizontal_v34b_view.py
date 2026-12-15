"""Visual research dashboard, V3.4B. No network requests or trading actions."""
from pathlib import Path
import json
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data import quant_features_lux_horizontal_v34b as v

GREEN='#299879'; RED='#d06568'; BLUE='#7497c5'; NEUTRAL='#8a96a5'
def utc(x):return pd.to_datetime(x,unit='ms',utc=True)
def fmt(x,d=2):return f'{x:+.{d}f}%' if pd.notna(x) else '—'
def money(x):return f'{x:,.2f} USDT'
def numeric(x):return f'{x:.2f}' if pd.notna(x) else '—'
def export(st,label,f,name):st.download_button(label,f.to_csv(index=False).encode('utf-8'),name,mime='text/csv',key='v34b_dl_'+name)
def layout(fig,height=320):
    fig.update_layout(height=height,margin=dict(l=12,r=12,t=28,b=12),legend=dict(orientation='h',y=1.1),xaxis_rangeslider_visible=False);return fig

def period_chart(q,key,monthly=False):
    fig=go.Figure()
    if monthly:
        for cost,label,col in [('base','Normal',GREEN),('stress','Estrés',BLUE)]:
            d=q[q.cost==cost];fig.add_bar(x=d.month.map(v.LABELS),y=d[key],name=label,marker_color=col,hovertemplate='%{y:.3f}%<extra></extra>')
        fig.update_layout(barmode='group')
    else:
        fig.add_bar(x=q.month.map(v.LABELS),y=q[key],marker_color=[GREEN if x>0 else RED for x in q[key]],hovertemplate='%{y:.3f}%<extra></extra>')
    fig.add_hline(y=0,line_color=NEUTRAL,line_width=1);fig.update_yaxes(ticksuffix='%');return layout(fig)

def strategy_atlas(st,s,months):
    st.subheader('Explorá las 16 hipótesis')
    st.caption('Salida temporal 30m · sin TP/SL · retorno neto por oportunidad, no por cartera.')
    q=s[(s['sample']=='FULL')&(s.horizon_min==30)&s.month.isin(months)]
    for family,title in [(v.RULES[:9],'Familias estructurales originales'),(v.ADV,'Selección avanzada y variantes B')]:
        st.markdown('**'+title+'**')
        for off in range(0,len(family),3):
            cols=st.columns(3)
            for col,r in zip(cols,family[off:off+3]):
                d=q[q.rule==r];n=int(d.evaluable.sum());pos=int((d.mean_pct>0).sum());mean=(d.mean_pct*d.evaluable).sum()/n if n else np.nan
                with col:
                    with st.container(border=True):
                        st.markdown('**'+v.NAMES[r]+'**')
                        st.caption(v.DESCRIPTIONS[r])
                        st.metric('Media ponderada 30m',fmt(mean,3))
                        st.caption(f'{n:,} oportunidades · {pos}/{len(months)} períodos positivos')
                        st.progress(pos/len(months))
                        st.caption('Cartera 1m disponible' if r in v.ADV else 'Solo estudio 30m')
    with st.expander('Detalle estadístico / exportación'):
        st.dataframe(q.assign(estrategia=q.rule.map(v.NAMES)),use_container_width=True);export(st,'CSV de hipótesis',q,'lux_v34b_atlas.csv')

def chart_trade(root,e,w,trade,h,tp,sl):
    """PRE optional from verified V32 parent; POST always from audited 1m export."""
    fig=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.8,.2],vertical_spacing=.045)
    note='PRE 30m no disponible en el padre local; se muestra exclusivamente POST auditado.'
    parent=root.parent/('lux_v32_dec_11d' if e.month=='dec' else f'lux_v32_{e.month}_full')
    try:
        m=v.v.manifest(parent);plan=json.loads((root/'summary.json').read_text())['months'][e.month]
        if v.v.digest(parent)!=plan['parent_sha256']:raise ValueError('Padre distinto')
        d=v.v.checked(parent,m,e.symbol+'_bars.csv.gz');d=d[d.close_ms.between(e.signal_ms-48*1800000,e.signal_ms)]
        if len(d):
            fig.add_trace(go.Candlestick(x=utc(d.close_ms),open=d.open,high=d.high,low=d.low,close=d.close,name='PRE 30m'),row=1,col=1)
            fig.add_trace(go.Bar(x=utc(d.close_ms),y=d.quote_volume,name='Volumen PRE 30m',marker_color=NEUTRAL),row=2,col=1);note='PRE 30m (24h, incluye vela de señal) y POST 1m: escalas temporales distintas.'
    except (OSError,ValueError,KeyError,TypeError):pass
    d=w[w.close_ms<=e.signal_ms+max(h,30)*60000]
    fig.add_trace(go.Candlestick(x=utc(d.close_ms),open=d.open,high=d.high,low=d.low,close=d.close,name='POST 1m'),row=1,col=1)
    fig.add_trace(go.Bar(x=utc(d.close_ms),y=d.quote_volume,name='Volumen POST 1m',marker_color=BLUE),row=2,col=1)
    for y,n,c in [(e.focus_high,'Horizontal superior',BLUE),(e.focus_low,'Horizontal inferior',BLUE),(trade.entry_price,'Entrada',NEUTRAL),(trade.entry_price*(1+tp/100),'TP',GREEN),(trade.entry_price*(1-sl/100),'SL',RED)]:fig.add_hline(y=float(y),line_color=c,line_dash='dot',annotation_text=n,row=1,col=1)
    fig.add_trace(go.Scatter(x=[utc(trade.entry_ms),utc(trade.exit_ms)],y=[trade.entry_price,trade.exit_price],mode='markers',marker=dict(size=10,color=[BLUE,GREEN if trade.net_pct>0 else RED]),name='Entrada / salida'),row=1,col=1)
    fig.update_xaxes(rangeslider_visible=False);return layout(fig,530),note

def render_lux_v34b(st,root):
    root=Path(root).parent/'lux_v34b_102d'
    st.title('LUX · Estrategias y cartera')
    st.caption('V3.4B · Investigación offline LONG · UTC · población UNSEEN_SYMBOLS · cooldown 120m · confirmación 30m / ejecución 1m')
    if not (root/'summary.json').exists():
        st.info('Falta preparar el dataset auditado V3.4B. Desde la raíz del repositorio ejecutá:');st.code('python -m engine.live.data.quant_features_lux_horizontal_v34b prepare',language='bash');return
    @st.cache_data(show_spinner='Verificando dataset V3.4B…')
    def dataset(path,signature):return v.load(path)
    try:
        signature=tuple((root/n).stat().st_mtime_ns for n in ('summary.json',)+v.FILES);m,e,b,p,s=dataset(str(root),signature)
    except (OSError,ValueError,KeyError,AssertionError) as err:st.error('Dataset no válido: '+str(err));return
    months=st.multiselect('Períodos',list(v.MONTHS),default=list(v.MONTHS),format_func=lambda x:v.LABELS[x],key='v34b_months')
    months=[x for x in v.MONTHS if x in months]
    if not months:st.info('Seleccioná al menos un período.');return
    n_days=sum((m['months'][x]['end_ms']-m['months'][x]['start_ms'])//86400000 for x in months);n_events=sum(m['months'][x]['events'] for x in months);n_windows=len(e[e.month.isin(months)])
    c=st.columns(4);c[0].metric('Días de estudio',n_days);c[1].metric('Activaciones 30m',f'{n_events:,}');c[2].metric('Hipótesis LONG',16);c[3].metric('Ventanas auditadas 1m',n_windows)
    tabs=st.tabs(['Estrategia y simulador','Atlas · 16 hipótesis','Comparador','Auditoría y alcance','Ranking global','Candidatas congeladas'])
    with tabs[1]:strategy_atlas(st,s,months)
    with tabs[3]:
        st.subheader('Cobertura verificable');st.caption('Los hashes se comprueban al cargar. Los originales V32/V33 quedan intactos.')
        for x in months:
            q=e[e.month==x];st.markdown(f'**{v.LABELS[x]}** — {len(q)} ventanas de 240m · {len(q)*8} grupos reconciliados');st.progress(1.)
        diff=pd.DataFrame([r for a in m['audits'] for r in a['open_differences']]);st.write('Aperturas diferentes admitidas dentro de H/L comunes (bps)');st.dataframe(diff,use_container_width=True)
        st.warning('Modelo: patrimonio contable, no mark-to-market; no liquidaciones, funding, margen de mantenimiento, profundidad, lotes ni latencia. Orden intravela conservador SL primero si no lo determina la apertura. Prioridad por volumen relativo y sin duplicar símbolo activo. Cooldown por mes heredado; no se recalcula entre límites. Los días nuevos no son holdout ciego de la optimización.')
        with st.expander('Manifiesto de procedencia'):st.json(m)
    with tabs[4]:
        st.subheader('Optimización global de cartera')
        st.caption('Ranking de investigación, no validación independiente. Cada período reinicia su capital; parámetros de costes fijos 4+1 bps por lado y +10 bps de estrés. Las fechas de esta pestaña dependen del archivo de matriz elegido, no del selector superior.')
        matrices=v.matrix_catalog(root)
        if not matrices:
            st.info('Aún no hay una matriz global local. Podés usar el mapa TP/SL del simulador inmediatamente, o generar la matriz en una terminal.')
            st.code('nice -n 19 ionice -c 3 python -u -m engine.live.data.quant_features_lux_horizontal_v34b matrix',language='bash');st.caption('Alternativa sin recalcular: importar el ZIP de resultados de los 91 días con el comando import-ranking.')
        else:
            mp=st.selectbox('Corrida de optimización',list(range(len(matrices))),format_func=lambda i:matrices[i][0].name,key='v34b_global_run');path,meta=matrices[mp]
            st.caption('Períodos: '+', '.join(v.LABELS[m] for m in meta['months'])+' · '+f"{meta['simulations']:,} simulaciones")
            gr=st.selectbox('Familia de la matriz',meta['rules'],format_func=lambda r:v.NAMES[r],key='v34b_global_rule');c=st.columns(3);maxlev=c[0].slider('Leverage máximo',1,10,5,key='v34b_rank_lev');maxdd=c[1].slider('DD contable máximo %',1,100,20,key='v34b_rank_dd');positive=c[2].checkbox('Positiva en todos los períodos y costes',True,key='v34b_rank_pos',disabled=meta['kind']=='REFERENCE_RANKING')
            if meta['kind']=='REFERENCE_RANKING':
                positive=True;st.caption('Ranking importado de las 20,16 millones de simulaciones anteriores. Contiene únicamente configuraciones positivas en ambos escenarios; no incluye diciembre.')
            try:
                d=v.ranking(path,meta,gr,maxlev,maxdd,positive);st.metric('Configuraciones que cumplen',len(d));st.caption('Orden: maximiza el peor período con estrés. Una región de parámetros no equivale a observaciones independientes.')
                if not d.empty:
                    top=d.iloc[0];c=st.columns(4);c[0].metric('Peor período estrés',fmt(top.worst_stress_pct));c[1].metric('TP / SL',f'{top.tp_pct:g}% / −{top.sl_pct:g}%');c[2].metric('Time Exit',f'{top.horizon_min:g}m');c[3].metric('Slots / leverage',f'{top.slots:g} / x{top.leverage:g}');st.dataframe(d.head(100),use_container_width=True);export(st,'Exportar ranking filtrado',d,'lux_v34b_global_rank.csv')
            except (OSError,ValueError,KeyError) as err:st.error(str(err))
    with tabs[5]:
        st.subheader('Candidatas previamente definidas')
        st.caption('Reproduce las ocho configuraciones evaluadas en diciembre, sin reoptimizar. Diciembre no fue totalmente ciego: ya conocíamos sus medias temporales. Costes estándar, capital inicial 1.000 USDT, reinversión.')
        if st.button('Evaluar candidatas en los períodos seleccionados',key='v34b_frozen_run'):
            rows=[]
            for name,(r0,h0,tp0,sl0,slot0,lev0) in v.CANDIDATES.items():
                q0=v.select(e,months,[r0]);t0=v.trades(q0,b,h0,tp0,sl0);mm=v.monthly(t0,months,slot0,lev0,1000.);a,*_=v.simulate(t0,slot0,lev0);a1,*_=v.simulate(t0,slot0,lev0,stress=True)
                row=dict(candidata=name,capital_final=a['end_equity'],capital_estrés=a1['end_equity'],dd_contable=a['book_drawdown_pct'])
                for x in mm.itertuples():row[x.month+'_'+x.cost]=x.return_pct
                rows.append(row)
            st.session_state['v34b_frozen']=(signature,tuple(months),pd.DataFrame(rows))
        frozen=st.session_state.get('v34b_frozen')
        if frozen is not None and frozen[:2]==(signature,tuple(months)):
            d=frozen[2];fig=go.Figure();fig.add_bar(x=d.candidata,y=d.capital_final,name='Normal',marker_color=GREEN);fig.add_bar(x=d.candidata,y=d.capital_estrés,name='Estrés',marker_color=BLUE);fig.update_layout(barmode='group');st.plotly_chart(layout(fig,390),use_container_width=True,key='v34b_frozen_chart');st.dataframe(d,use_container_width=True);export(st,'Exportar candidatas',d,'lux_v34b_frozen.csv')
    with tabs[0]:
        rule=st.selectbox('Estrategia',list(v.RULES),index=v.RULES.index('B_RANGE_RATIO_2H_LE1'),format_func=lambda r:v.NAMES[r],key='v34b_rule');st.subheader(v.NAMES[rule]);st.write(v.DESCRIPTIONS[rule]);st.caption('Candidata de investigación, no estrategia aprobada para operar.' if rule=='B_RANGE_RATIO_2H_LE1' else 'Hipótesis de investigación; no se presupone ventaja económica.')
        sh=st.selectbox('Horizonte del estudio temporal 30m',list(v.v.v3.HORIZONS),index=0,key='v34b_screen_h');screen=s[(s.rule==rule)&(s['sample']=='FULL')&(s.horizon_min==sh)&s.month.isin(months)]
        n=int(screen.evaluable.sum());avg=(screen.mean_pct*screen.evaluable).sum()/n if n else np.nan;pos=int((screen.mean_pct>0).sum());c=st.columns(3);c[0].metric('Oportunidades',n);c[1].metric('Media por oportunidad',fmt(avg,3));c[2].metric('Períodos positivos',f'{pos}/{len(months)}');st.plotly_chart(period_chart(screen,'mean_pct'),use_container_width=True,key='v34b_screenchart');st.caption('Gráfico anterior: salida exclusivamente temporal sobre datos 30m; no equivale a rentabilidad de cartera.')
        if rule not in v.ADV:
            st.info('Esta hipótesis todavía no tiene cobertura completa 1m. Se muestra su resultado temporal, no se extrapola cartera.')
            with tabs[2]:st.info('Elegí una de las siete hipótesis avanzadas en el simulador para comparar carteras.')
            return
        st.markdown('### Simulación de cartera · 1m')
        union=st.multiselect('Combinar con otras hipótesis (unión sin duplicados)',[r for r in v.ADV if r!=rule],format_func=lambda r:v.NAMES[r],key='v34b_union_'+rule);rules=[rule]+union
        presets=['Personalizada']+[k for k,val in v.CANDIDATES.items() if val[0]==rule and not union];preset=st.selectbox('Configuración inicial',presets,index=1 if len(presets)>1 else 0,key='v34b_preset_'+rule+str(bool(union)));_,dh,dt,ds,dslot,dlev=v.CANDIDATES.get(preset,(rule,30,5.,4.25,2,5));pk='v34b_'+rule+'_'+preset
        sample=st.radio('Muestra',['FULL','OLD','NEW'],format_func=lambda x:{'FULL':'Período completo','OLD':'Días 1–15 (Sep–Nov)','NEW':'Días 16–fin (Sep–Nov)'}[x],horizontal=True,key='v34b_sample')
        active_months=[x for x in months if sample=='FULL' or x!='dec'];purge=st.checkbox('Excluir del tramo OLD señales cuyo POST máximo cruza el día 16',value=True,key='v34b_purge') if sample=='OLD' else False
        if not active_months:st.info('La división OLD/NEW no aplica a diciembre.');return
        c=st.columns(4);capital=c[0].number_input('Capital inicial USDT',min_value=1.,value=1000.,step=100.,key='v34b_cap');h=c[1].selectbox('Time Exit · min',list(v.HORIZONS),index=v.HORIZONS.index(dh),key=pk+'_h');tp=c[2].selectbox('TP %',list(v.v.GRID),index=int(dt*4)-1,key=pk+'_tp');sl=c[3].selectbox('SL % · magnitud',list(v.v.GRID),index=int(ds*4)-1,key=pk+'_sl')
        c=st.columns(2);slots=c[0].slider('Slots simultáneos',1,10,dslot,key=pk+'_slots');lev=c[1].slider('Apalancamiento',1,10,dlev,key=pk+'_lev');compound=st.checkbox('Reinvertir capital',value=True,key='v34b_compound')
        with st.expander('Supuestos de ejecución'):
            c=st.columns(3);fee=c[0].number_input('Comisión / lado bps',0.,100.,4.,key='v34b_fee');slip=c[1].number_input('Slippage / lado bps',0.,100.,1.,key='v34b_slip');stress=c[2].number_input('Estrés adicional / lado bps',0.,100.,10.,key='v34b_stress')
            st.caption(f'Margen inicial por slot {money(capital/slots)} · exposición {money(capital/slots*lev)}. El SL representa {sl*lev:.2f}% del margen antes de costes.')
        st.caption('Modelo de margen aproximado: sin liquidaciones, funding ni DD mark-to-market. Simulación continua entre las fechas seleccionadas; las fechas omitidas no generan señales. Retornos por período se calculan con reinicio de capital y se atribuyen por fecha de señal.')
        q=v.select(e,active_months,rules,sample,purge,h)
        if q.empty:st.info('No hay señales en la selección.');return
        try:
            t=v.trades(q,b,h,tp,sl,fee,slip,stress);r,taken,omitted,ledger=v.simulate(t,slots,lev,capital,False,compound);rs,ts,os,ls=v.simulate(t,slots,lev,capital,True,compound);monthly=v.monthly(t,active_months,slots,lev,capital,compound)
        except ValueError as err:st.error(str(err));return
        c=st.columns(3);c[0].metric('Capital final',money(r['end_equity']),fmt(r['return_pct']));c[1].metric('Capital con estrés',money(rs['end_equity']),fmt(rs['return_pct']));c[2].metric('Drawdown contable',fmt(r['book_drawdown_pct']),delta=None)
        c=st.columns(3);c[0].metric('Ejecutadas',f"{r['executed']}/{len(t)}");c[1].metric('Profit Factor monetario',numeric(r['profit_factor']));c[2].metric('Win rate ejecutado',fmt(r['win_pct']));st.progress(r['executed']/len(t));st.caption(f"{r['omitted']} señales omitidas por capacidad, símbolo activo o efectivo; {int(t.ambiguous.sum())} salidas con orden intravela ambiguo.")
        st.markdown('**Evolución de capital · simulación continua**');fig=go.Figure()
        for l,name,color in [(ledger,'Normal',GREEN),(ls,'Estrés',BLUE)]:
            if not l.empty:
                x=[int(t.entry_ms.min())]+l.time_ms.tolist();y=[capital]+l.equity_book.tolist();fig.add_scatter(x=utc(x),y=y,mode='lines',line=dict(color=color,shape='hv'),name=name)
        st.plotly_chart(layout(fig,370),use_container_width=True,key='v34b_equity');st.markdown('**Estabilidad por período**');st.plotly_chart(period_chart(monthly,'return_pct',True),use_container_width=True,key='v34b_monthly')
        st.caption('Positivos normal / estrés: '+str(int((monthly[monthly.cost=='base'].return_pct>0).sum()))+'/'+str(len(active_months))+' · '+str(int((monthly[monthly.cost=='stress'].return_pct>0).sum()))+'/'+str(len(active_months)))
        if not taken.empty:
            counts=taken.reason.value_counts();fig=go.Figure(go.Bar(x=counts.index,y=counts.values,marker_color=[GREEN if x=='TP' else RED if x=='SL' else BLUE for x in counts.index]));st.markdown('**Cómo salen las operaciones**');st.plotly_chart(layout(fig,230),use_container_width=True,key='v34b_reasons')
            st.markdown('**Inspección individual**');ids=taken.sort_values('entry_ms').event_id.tolist();which=st.selectbox('Operación ejecutada',ids,format_func=lambda i:f"{i.split(':')[0]} · {utc(int(i.split(':')[-1])):%d/%m %H:%M} · {taken.loc[taken.event_id.eq(i),'underlying_net_pct'].iloc[0]:+.3f}% neto",key='v34b_trade_'+rule);a=taken[taken.event_id==which].iloc[0];ev=q[q.event_id==which].iloc[0];w=b[b.event_id==which].sort_values('close_ms');c=st.columns(4);c[0].metric('PnL de cartera',money(a.pnl));c[1].metric('Salida',str(a.reason));c[2].metric('Duración',f'{a.duration_min}m');c[3].metric('Volumen relativo',f'{ev.volume_ratio:.2f}x');fig,note=chart_trade(root,ev,w,a,h,tp,sl);st.plotly_chart(fig,use_container_width=True,key='v34b_tradechart');st.caption(note)
            with st.expander('Contexto conocido al cierre de señal'):
                st.write({'Ratio rango PRE 2h':float(ev.range_ratio_2h),'Breadth PRE 6h %':float(ev.breadth_up_6h_pct_prev),'Base máxima horas':float(ev.base_hours_3pct),'Retorno vela ruptura %':float(ev.signal_return_pct),'Antigüedad horizontal h':float(ev.focus_age_hours),'ROOM %':float(ev.room_pct) if ev.room_known else None})
        with st.expander('Tablas forenses y exportación'):
            st.dataframe(monthly,use_container_width=True);st.dataframe(taken,use_container_width=True);export(st,'Operaciones ejecutadas',taken,'lux_v34b_trades.csv');st.dataframe(omitted,use_container_width=True);export(st,'Oportunidades omitidas',omitted,'lux_v34b_omitted.csv');export(st,'Ledger de cartera',ledger,'lux_v34b_ledger.csv');export(st,'Resultados por período',monthly,'lux_v34b_periods.csv')
        st.markdown('### Mapa TP/SL · 400 combinaciones')
        st.caption('Mantiene Time Exit, slots, leverage, costes y muestra seleccionados. Orden por peor retorno mensual bajo estrés; exploratorio. Capital reiniciado por período. No altera la configuración de referencia.')
        gridkey=(signature,tuple(active_months),tuple(rules),sample,purge,h,slots,lev,fee,slip,stress,compound)
        if st.button('Calcular mapa y ranking',key='v34b_map'):
            with st.spinner('Simulando 400 combinaciones por período…'):
                st.session_state['v34b_map_result']=(gridkey,v.heatmap(q,b,active_months,h,slots,lev,fee,slip,stress,compound))
        saved=st.session_state.get('v34b_map_result')
        if saved and saved[0]==gridkey:
            ar=saved[1];z=ar[:,1,:,0];worst=np.min(z,axis=0);valid=np.isfinite(ar[:,:,:,0]).all(axis=(0,1))&(ar[:,:,:,3]>0).all(axis=(0,1));both=valid&(ar[:,:,:,0]>0).all(axis=(0,1));st.metric('Combinaciones positivas en todos los períodos y costes',int(both.sum()));fig=go.Figure(go.Heatmap(x=v.v.GRID,y=v.v.GRID,z=np.where(valid,worst,np.nan).reshape(20,20).T,colorscale='RdYlGn',zmid=0,colorbar=dict(title='Peor estrés %')));fig.update_layout(xaxis_title='TP %',yaxis_title='SL % (magnitud)');st.plotly_chart(layout(fig,410),use_container_width=True,key='v34b_heat');rank=pd.DataFrame({'TP %':np.repeat(v.v.GRID,20),'SL %':np.tile(v.v.GRID,20),'Peor estrés %':worst,'DD contable peor %':np.min(ar[:,:,:,1],axis=(0,1)),'Positiva en todos':both,'Comparable':valid});st.dataframe(rank[valid].sort_values('Peor estrés %',ascending=False).head(20),use_container_width=True);export(st,'Exportar 400 combinaciones',rank,'lux_v34b_grid.csv')
    with tabs[2]:
        # Executed after simulator: same settings for fair comparison, independent portfolios.
        st.subheader('Comparación de estrategias');st.caption('Carteras independientes con los mismos parámetros actuales; no se suman. Las variantes comparten eventos.')
        chosen=st.multiselect('Comparar hipótesis avanzadas',list(v.ADV),default=['NEW_B','B_RANGE_RATIO_2H_LE1','B_BREADTH_PRE50','B_BASE_3_4_6'],format_func=lambda r:v.NAMES[r],key='v34b_compare')
        if st.button('Comparar con parámetros del simulador',key='v34b_compare_run') and chosen:
            rows=[]
            for r0 in chosen:
                q0=v.select(e,active_months,[r0],sample,purge,h)
                if q0.empty:continue
                try:
                    t0=v.trades(q0,b,h,tp,sl,fee,slip,stress);a,*_=v.simulate(t0,slots,lev,capital,False,compound);a1,*_=v.simulate(t0,slots,lev,capital,True,compound);mm=v.monthly(t0,active_months,slots,lev,capital,compound);rows.append(dict(estrategia=v.NAMES[r0],normal=a['return_pct'],estrés=a1['return_pct'],drawdown=a['book_drawdown_pct'],ejecutadas=a['executed'],oportunidades=len(t0),períodos_positivos=int((mm[mm.cost=='stress'].return_pct>0).sum())))
                except ValueError as err:st.warning(v.NAMES[r0]+': '+str(err))
            if rows:
                d=pd.DataFrame(rows);fig=go.Figure();fig.add_bar(x=d.estrategia,y=d.normal,name='Normal',marker_color=GREEN);fig.add_bar(x=d.estrategia,y=d.estrés,name='Estrés',marker_color=BLUE);fig.update_layout(barmode='group');st.plotly_chart(layout(fig,350),use_container_width=True,key='v34b_comparison');st.dataframe(d,use_container_width=True);export(st,'CSV comparador',d,'lux_v34b_comparison.csv')
