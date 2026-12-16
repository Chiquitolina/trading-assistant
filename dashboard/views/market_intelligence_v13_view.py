"""Read-only V1.3 dashboard. No network downloads or trading in Streamlit."""
import argparse,html,json,sqlite3,time,math
from pathlib import Path
from contextlib import closing
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
from engine.live.data.market_intelligence_v1 import TF,MIN
from engine.live.data.market_intelligence_live_v11 import boundary
from engine.live.data.market_intelligence_v12 import Context,num,frame_context
from engine.live.data.regime_intelligence_v13 import evaluate,historical_rows,lifecycle
from engine.live.data.market_flow_v13 import cvd

p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--live-db',required=True);p.add_argument('--intelligence-db',required=True);p.add_argument('--flow-history');args=p.parse_args()
st.set_page_config(page_title='Quant System · Intelligence V1.3',layout='wide')
GREEN='#35b798';RED='#ef6066';AMBER='#e3b35b';GRAY='#999fa7';WHITE='#e3e6ec';PANEL='#1a1d23'
st.markdown('''<style>
.stApp{background:#101318;color:#e3e6ec}.block-container{max-width:1510px;padding-top:1.8rem}.mi-card{background:#1a1d23;border:1px solid #353b45;border-radius:12px;padding:15px 18px;min-height:130px;margin-bottom:8px}.mi-k{font-size:11px;letter-spacing:.11em;color:#a4abb6;font-weight:700}.mi-v{font-size:31px;line-height:1.2;font-weight:750;margin:7px 0;letter-spacing:-.7px}.mi-d{font-size:12px;color:#a4abb6}.mi-title{font-size:30px;font-weight:800;letter-spacing:-.8px}.mi-strip{display:flex;height:22px;border-radius:4px;overflow:hidden;margin:10px 0}.mi-strip div{text-align:center;font-weight:700;font-size:12px;line-height:22px;color:white}.mi-phase{display:inline-block;padding:7px 12px;border-radius:5px;background:#272e38;margin:3px;font-size:12px}
</style>''',unsafe_allow_html=True)

def esc(x):return html.escape(str(x))
def fmt(x,suffix='',digits=2,signed=False):
    a=num(x);return 'N/D' if a is None else (f'{a:+,.{digits}f}' if signed else f'{a:,.{digits}f}')+suffix

def utc(t):return str(pd.to_datetime(int(t),unit='ms',utc=True))[:19]+' UTC' if num(t) is not None else 'N/D'
def color(v):return GREEN if num(v) is not None and float(v)>0 else RED if num(v) is not None and float(v)<0 else GRAY

def card(k,v,d='',c=WHITE):return f'<div class="mi-card"><div class="mi-k">{esc(k)}</div><div class="mi-v" style="color:{c}">{esc(v)}</div><div class="mi-d">{esc(d)}</div></div>'
def cards(items):
    for col,item in zip(st.columns(len(items)),items):col.markdown(card(*item),unsafe_allow_html=True)

def layout(fig,height=420):
    fig.update_layout(template='plotly_dark',paper_bgcolor=PANEL,plot_bgcolor=PANEL,height=height,margin=dict(l=14,r=20,t=35,b=20),hovermode='x unified',legend=dict(orientation='h'));fig.update_xaxes(gridcolor='#303640');fig.update_yaxes(gridcolor='#303640');return fig

def plot(fig,key,height=420):st.plotly_chart(layout(fig,height),width='stretch',key=key)

@st.cache_data(show_spinner=False)
def load_context(path,stamp):return Context.historical(path)
@st.cache_data(show_spinner=False)
def load_flow(path,stamp):return pd.read_csv(path).set_index('close_ms')

def historical_flow(tf,t,start):
    if not args.flow_history:return {},[]
    root=Path(args.flow_history);path=root/f'{tf}.csv.gz';mp=root/'manifest.json'
    if not path.is_file() or not mp.is_file():return {},[]
    meta=json.loads(mp.read_text())
    if meta.get('pilot'):return {},[]
    d=load_flow(str(path),path.stat().st_mtime_ns);c=boundary(t,tf);r=d.loc[c].to_dict() if c in d.index else {};r.update(close_ms=c) if r else None
    seq=[(int(i),v.to_dict()) for i,v in d.loc[(d.index>=start)&(d.index<=t)].iterrows()];return r,seq

def read_live(t,start,tf):
    path=Path(args.intelligence_db);empty=({},[],{},[],{},{});
    if not path.is_file():return empty
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=5)) as db:
        row=db.execute('SELECT payload FROM status WHERE id=1').fetchone();status=json.loads(row[0]) if row else {};settle=int(status.get('settle',90))*1000;cut=t-settle
        current={};assets={}
        for k in TF:
            c=boundary(cut,k);row=db.execute('SELECT payload FROM flow WHERE tf=? AND close_ms=? AND observed_ms<=? ORDER BY observed_ms DESC LIMIT 1',(k,c,t)).fetchone();current[k]=json.loads(row[0]) if row else {}
            row=db.execute('SELECT payload FROM flow_assets WHERE tf=? AND close_ms=? AND observed_ms<=?',(k,c,t)).fetchone();assets[k]=json.loads(row[0]) if row else {}
        rows={}
        for c,o,v in db.execute('SELECT close_ms,observed_ms,payload FROM flow WHERE tf=? AND close_ms>=? AND close_ms<=? AND observed_ms<=? ORDER BY close_ms,observed_ms',(tf,start,boundary(cut,tf),t)):rows[c]=json.loads(v)
        rseq=[(c,json.loads(v)) for c,v in db.execute('SELECT close_ms,payload FROM regime WHERE close_ms>=? AND close_ms<=? AND observed_ms<=? ORDER BY close_ms',(start,boundary(cut,'5m'),t))]
        row=db.execute('SELECT payload FROM regime WHERE close_ms=? AND observed_ms<=?',(boundary(cut,'5m'),t)).fetchone();r=json.loads(row[0]) if row else {}
        return current,sorted(rows.items()),r,rseq,assets,status

def flow_pressure(r):return num(r.get('pressure_pct')) if not r.get('pilot') else None

def overview(ctx,t,flows):
    cols=st.columns(3);bt=cols[0].selectbox('BTC Regime',list(TF),index=3,key='ov_b');br=cols[1].selectbox('Market Breadth',list(TF),index=2,key='ov_r');fl=cols[2].selectbox('Market Flow',list(TF),index=4,key='ov_f');rows=ctx.rows(t)
    rb=rows[bt];rr=rows[br];rf=rows[fl];flow=flows.get(fl,{})
    cards([('BTC REGIME · '+bt,fmt(rb.get('return_pct'),'%',signed=True),'BTC 24h '+fmt(rb.get('btc_return_24h'),'%',signed=True)+' · cierre '+utc(rb.get('close_ms')),color(rb.get('return_pct'))),('MARKET BREADTH · '+br,fmt(rr.get('breadth'),'%'),'Cobertura '+fmt(rr.get('coverage_pct'),'%')+' · positivos',color((num(rr.get('breadth'))-50) if num(rr.get('breadth')) is not None else None)),('MARKET FLOW · '+fl,fmt(rf.get('median_relative_volume'),'×'),'Presión agresora '+fmt(flow_pressure(flow),'%',signed=True)+' · distinta de RV',color(flow_pressure(flow)))])
    table=[]
    for tf,r in rows.items():
        f=frame_context(r);v=flows.get(tf,{});table.append({'TF':tf,'BTC %':f['btc'],'Breadth %':f['breadth'],'RV ×':f['volume'],'Regime V1.2':f['state'],'Taker pressure %':flow_pressure(v),'Coverage %':f['coverage'],'Close UTC':utc(r.get('close_ms'))})
    st.dataframe(pd.DataFrame(table),hide_index=True,width='stretch');st.caption('V1.2 permanece disponible en su archivo original. Overview V1.3 integra flujo agresor sin reemplazar métricas previas.')

def regime_page(r,seq,ctx,t,tf,flows):
    g=r.get('global',{});frames=r.get('frames',{});f=frames.get(tf,{})
    st.markdown(card('GLOBAL MARKET REGIME · 1h / 4h / 1D',g.get('state','N/D')+' · '+g.get('phase','N/D'),'Contexto descriptivo · observado '+utc(r.get('observed_ms')),color(g.get('direction'))),unsafe_allow_html=True)
    life=lifecycle(seq);duration=life[-1]['persistence_min'] if life and seq[-1][0]==r.get('close_ms') else None
    cards([('ALIGNMENT',fmt(g.get('alignment'),'',0,True),'TF válidas '+str(g.get('valid_frames',0))+'/7 · divergencia '+('sí' if g.get('divergence') is True else 'no' if g.get('divergence') is False else 'N/D'),color(g.get('alignment'))),('INTENSITY',fmt(g.get('intensity'),'/100',0),'Breadth + eficiencia direccional',WHITE),('PERSISTENCE',fmt(duration,' min',0),'Muestras válidas contiguas',WHITE)])
    st.markdown('### Regime detail · '+tf)
    cards([('TREND EFFICIENCY',fmt(f.get('trend_strength'),'/100',0),'Retorno 23 velas '+fmt(f.get('return_23'),'%',signed=True),color(f.get('return_23'))),('PARTICIPATION',fmt(f.get('breadth'),'%'),'Δ contra 3 velas '+fmt(f.get('breadth_momentum'),' pp',signed=True),color(f.get('breadth_momentum'))),('VOLATILITY',fmt(f.get('vol_ratio'),'×'),'RMS 6 vs 17 retornos previos',AMBER),('EXHAUSTION',fmt(f.get('exhaustion_score'),'/100',0),'Heurística, no probabilidad',AMBER)])
    fr=flows.get(tf,{});fp=flow_pressure(fr);st.caption('Convicción agresora · '+tf+' · presión '+fmt(fp,'%',signed=True)+' · cobertura '+fmt(fr.get('coverage_pct'),'%')+'. Flujo B se muestra separado; aún no se usa para clasificar A.')
    phases=['COMPRESSION','EXPANSION','PERSISTENCE','EXHAUSTION_CANDIDATE','RECOVERY','CONTRACTION','TRANSITION'];st.markdown(''.join(f'<span class="mi-phase" style="border:1px solid {AMBER if x==g.get("phase") else "#353b45"};color:{AMBER if x==g.get("phase") else GRAY}">{esc(x)}</span>' for x in phases),unsafe_allow_html=True);st.caption('Las fases no siguen obligatoriamente una secuencia; reversión confirmada queda para validación posterior.')
    table=[dict(TF=k,Dirección=v.get('state'),Fase=v.get('phase'),**{'Retorno 23 %':v.get('return_23'),'Eficiencia /100':v.get('trend_strength'),'Vol ratio':v.get('vol_ratio'),'Breadth %':v.get('breadth'),'Intensidad':v.get('intensity'),'Exhaustion':v.get('exhaustion_score'),'Cobertura %':v.get('coverage_pct')}) for k,v in frames.items()];st.dataframe(pd.DataFrame(table),hide_index=True,width='stretch')
    if not seq:st.info('Todavía no hay muestras de régimen para esta ventana.');return
    x=pd.to_datetime([i for i,_ in seq],unit='ms',utc=True);ff=[v['frames'].get(tf,{}) for _,v in seq];gg=[v['global'] for _,v in seq]
    # Align price from available observed V1.1 snapshots, not historical revisions.
    price=[ctx.at(tf,v.get('observed_ms',i)).get('btc_price') for i,v in seq]
    fig=make_subplots(rows=4,cols=1,shared_xaxes=True,row_heights=[.38,.26,.23,.13],vertical_spacing=.06,subplot_titles=('BTC close available at evaluation','Participation / exhaustion','Volatility ratio / alignment','Global phase'),specs=[[{}],[{}],[{'secondary_y':True}],[{}]])
    fig.add_trace(go.Scatter(x=x,y=price,name='BTC',line=dict(color=WHITE),connectgaps=False),row=1,col=1)
    for k,n,c in [('breadth','Breadth',GREEN),('exhaustion_score','Exhaustion',AMBER)]:fig.add_trace(go.Scatter(x=x,y=[v.get(k) for v in ff],name=n,line=dict(color=c),connectgaps=False),row=2,col=1)
    fig.add_trace(go.Scatter(x=x,y=[v.get('vol_ratio') for v in ff],name='Vol ratio',line=dict(color=AMBER),connectgaps=False),row=3,col=1,secondary_y=False)
    fig.add_trace(go.Scatter(x=x,y=[v.get('alignment') for v in gg],name='Alignment',line=dict(color=GREEN,dash='dot'),connectgaps=False),row=3,col=1,secondary_y=True);fig.update_yaxes(range=[-100,100],row=3,col=1,secondary_y=True)
    fig.add_trace(go.Scatter(x=x,y=[1]*len(gg),mode='markers',marker=dict(symbol='square',size=8,color=[color(v.get('direction')) if v.get('phase') not in ('RECOVERY','EXHAUSTION_CANDIDATE','CONTRACTION') else AMBER for v in gg]),text=[v['state']+' / '+v['phase'] for v in gg],name='Phase',hovertemplate='%{text}<extra></extra>'),row=4,col=1);fig.update_yaxes(visible=False,row=4,col=1)
    plot(fig,'regime_timeline',690);tr=pd.DataFrame([v for v in life if v['transition']]);st.markdown('### Observed transitions')
    if len(tr):tr['UTC']=tr.time_ms.map(utc);st.dataframe(tr[['UTC','transition','alignment','intensity']].tail(50),hide_index=True,width='stretch')
    else:st.caption('Sin transición observable entre muestras contiguas.')

def flow_page(flows,seq,assets,tf,ctx,t):
    r=flows.get(tf,{});p=flow_pressure(r);share=num(r.get('buy_share_pct')) if p is not None else None
    state='N/D' if p is None else 'BUYER DOMINANCE' if p>5 else 'SELLER DOMINANCE' if p<-5 else 'BALANCED'
    strip='' if share is None else f'<div class="mi-strip"><div style="width:{share:.3f}%;background:#279478">{share:.1f}%</div><div style="width:{100-share:.3f}%;background:#bc555c">{100-share:.1f}%</div></div>'
    st.markdown(f'<div class="mi-card"><div class="mi-k">AGGRESSIVE MARKET PRESSURE · {esc(tf)}</div><div class="mi-v" style="color:{color(p)}">{state} · {fmt(p,"%",signed=True)}</div>{strip}<div class="mi-d">Buy / sell taker quote volume · cobertura {fmt(r.get("coverage_pct"),"%")} · cierre {esc(utc(r.get("close_ms")))} · observado {esc(utc(r.get("observed_ms")))}</div></div>',unsafe_allow_html=True)
    cards([('MARKET DELTA',fmt(num(r.get('delta_quote'))/1e6 if p is not None else None,' M',signed=True),'USDT · no capital neto',color(p)),('EQUAL WEIGHT',fmt(r.get('equal_pressure_pct') if p is not None else None,'%',signed=True),'Cada activo igual',color(r.get('equal_pressure_pct') if p is not None else None)),('SELL PARTICIPATION',fmt(r.get('sell_participation_pct') if p is not None else None,'%'),'Activos delta negativo',RED),('ABSORPTION PROXIES',fmt(r.get('absorption_candidates') if p is not None else None,'',0),'Desbalance + cuerpo/rango pequeño',AMBER)])
    cards([('BTC PRESSURE',fmt(r.get('btc_pressure_pct'),'% ',signed=True),'Solo BTC (independiente de cobertura)',color(r.get('btc_pressure_pct'))),('ALTCOIN PRESSURE',fmt(r.get('ex_btc_pressure_pct') if p is not None else None,'%',signed=True),'Ponderado, excluye BTC',color(r.get('ex_btc_pressure_pct') if p is not None else None)),('TAKER VOLUME',fmt(num(r.get('quote_volume'))/1e6 if p is not None else None,' M'),'USDT · compras + ventas',WHITE),('RELATIVE VOLUME',fmt(ctx.at(tf,t).get('median_relative_volume'),'×'),'Mediana V1.1 · 42 velas',AMBER)])
    st.markdown('### Flow across timeframes')
    table=[]
    for k in TF:
        v=flows.get(k,{});b=num(v.get('buy_share_pct')) if flow_pressure(v) is not None else None
        if b is None:bar='<div class="mi-d">N/D</div>'
        else:bar=f'<div class="mi-strip" style="margin:3px 0"><div style="width:{b:.3f}%;background:#279478">{b:.1f}%</div><div style="width:{100-b:.3f}%;background:#bc555c">{100-b:.1f}%</div></div>'
        st.markdown(f'<div style="display:grid;grid-template-columns:60px 1fr 95px;align-items:center;gap:12px"><b>{k}</b>{bar}<span style="color:{color(flow_pressure(v))}">{fmt(flow_pressure(v),"%",signed=True)}</span></div>',unsafe_allow_html=True)
        table.append({'TF':k,'Coverage %':v.get('coverage_pct'),'Valid':v.get('valid_symbols'),'Expected':v.get('configured_symbols'),'Observed UTC':utc(v.get('observed_ms'))})
    if seq:
        seq=[(i,v) for i,v in seq if not v.get('pilot')];step=TF[tf]*MIN
        if seq:
            lookup=dict(seq);seq=[(i,lookup.get(i,{})) for i in range(seq[0][0],seq[-1][0]+1,step)]
        if seq:
            x=pd.to_datetime([i for i,_ in seq],unit='ms',utc=True);v=[num(r.get('delta_quote')) for _,r in seq];y=[z/1e6 if z is not None else None for z in v];c=cvd(seq,step)
            fig=make_subplots(rows=3,cols=1,shared_xaxes=True,vertical_spacing=.08,subplot_titles=('Market Delta · M USDT','Market CVD · M USDT / segment resets','Weighted vs equal pressure (%)'))
            fig.add_trace(go.Bar(x=x,y=y,marker_color=[color(z) for z in y],name='Delta'),row=1,col=1)
            segments={}
            for i,(val,seg) in enumerate(c):
                if seg is not None:segments.setdefault(seg,[]).append((x[i],val/1e6))
            for k,a in segments.items():fig.add_trace(go.Scatter(x=[i[0] for i in a],y=[i[1] for i in a],name='CVD',showlegend=False,line=dict(color=WHITE),connectgaps=False),row=2,col=1)
            for k,n,c0 in [('pressure_pct','Weighted',GREEN),('equal_pressure_pct','Equal weight',AMBER),('ex_btc_pressure_pct','Ex BTC',GRAY)]:fig.add_trace(go.Scatter(x=x,y=[r.get(k) for _,r in seq],name=n,line=dict(color=c0),connectgaps=False),row=3,col=1)
            plot(fig,'flow_timeline',650);st.caption('CVD se reinicia al comienzo de la ventana, ante huecos, cobertura insuficiente o cambio de universo elegible. No mezcla flujos de cohortes distintas.')
    st.markdown('### Market Flow Heatmap · latest exact closed bars')
    if not any(assets.values()):st.info('Heatmap por activo disponible solo para los últimos snapshots LIVE. No se inventan datos históricos.');return
    names=sorted(set().union(*(set(v) for v in assets.values())));query=st.text_input('Filtrar símbolo','',key='flow_filter').upper();names=[s for s in names if query in s.upper()];sort=st.selectbox('Ordenar por',['Mayor presión vendedora','Mayor presión compradora','Mayor volumen'],key='flow_sort');n=st.selectbox('Activos visibles',[20,50,100,290],index=0)
    def key(s):
        a=assets.get(tf,{}).get(s,{});v=num(a.get('quote' if sort=='Mayor volumen' else 'pressure'));return (v is None,0 if v is None else v if sort=='Mayor presión vendedora' else -v)
    names=sorted(names,key=key)[:n]
    if not names:st.info('Sin coincidencias.');return
    z=[[num(assets.get(k,{}).get(s,{}).get('pressure')) for k in TF] for s in names];fig=go.Figure(go.Heatmap(x=list(TF),y=names,z=z,zmin=-100,zmax=100,colorscale=[[0,RED],[.5,'#313640'],[1,GREEN]],colorbar=dict(title='Delta %'),hoverongaps=False,hovertemplate='%{y} %{x}<br>%{z:.2f}%<extra></extra>'));fig.update_yaxes(autorange='reversed');plot(fig,'heatmap',max(340,min(3500,22*len(names)+100)))
    ranks=[dict(Symbol=s,**{'Pressure %':a.get('pressure'),'Delta USDT':a.get('delta'),'Volume USDT':a.get('quote'),'Return open-close %':a.get('return_pct'),'Trades':a.get('trades'),'Absorption proxy':a.get('absorption_proxy')}) for s,a in assets.get(tf,{}).items() if s in names];st.dataframe(pd.DataFrame(ranks),hide_index=True,width='stretch');st.caption('Proxy de absorción: |delta/volumen| ≥20% y cuerpo/rango ≤25%. No identifica órdenes pasivas ni footprint por precio.')

def page():
    st.markdown('<div class="mi-title">QUANT SYSTEM</div><div class="mi-d">UNIVERSAL MARKET INTELLIGENCE V1.3 · RESEARCH ONLY</div>',unsafe_allow_html=True)
    page_name=st.radio('Módulo',['Overview','Regime Intelligence','Market Flow','Data Quality'],horizontal=True);mode=st.radio('Modo',['LIVE','HISTORICAL'],horizontal=True);cols=st.columns(2);tf=cols[0].selectbox('Temporalidad',list(TF),index=3);days=cols[1].selectbox('Ventana (días)',[1,3,7,15,30,60,102],index=0);now=int(time.time()*1000);status={};assets={};t=now
    try:
        if mode=='LIVE':
            start=t-days*86400000;ctx=Context.live(args.live_db,start-2*86400000,t);flows,seq,r,rseq,assets,status=read_live(t,start,tf);age=(t-status.get('heartbeat_ms',0))/1000
            if not status or age>180 or status.get('pilot'):
                st.warning('V1.3 sin heartbeat fresco o base piloto. No se presenta como contexto LIVE válido.');flows={};assets={};r={}
            st.caption(f'LIVE · heartbeat V1.3 {fmt(age if status else None," s",0)} · universo {status.get("universe","N/D")} · snapshots observados; nunca se sustituye un cierre faltante por otro anterior.')
            if status and not status.get('flow_rest'):st.caption('Motor A activo; REST de flujo deshabilitado.')
        else:
            root=Path(args.run);meta=json.loads((root/'manifest.json').read_text());lo=pd.to_datetime(meta['btc_start_ms'],unit='ms',utc=True).date();hi=pd.to_datetime(meta['btc_end_ms']-1,unit='ms',utc=True).date();a,b=st.columns(2);date=a.date_input('Fecha UTC',hi,min_value=lo,max_value=hi);clock=b.time_input('Hora UTC',pd.Timestamp('23:55').time());t=int(pd.Timestamp.combine(date,clock).tz_localize('UTC').timestamp()*1000);start=max(t-days*86400000,int(meta['btc_start_ms']));ctx=load_context(str(root),tuple((str(q),q.stat().st_mtime_ns) for q in sorted(root.glob('*.csv.gz'))));flows={k:historical_flow(k,t,t)[0] for k in TF};seq=historical_flow(tf,t,start)[1] if page_name=='Market Flow' else [];r=evaluate(historical_rows(ctx,t));r['close_ms']=boundary(t,'5m');rseq=[]
            if page_name=='Regime Intelligence':
                # Fixed 5m evaluation, cap display at 7 days to keep VPS interactive.
                lo0=max(start,t-7*86400000);first=boundary(lo0,'5m');first+=5*MIN if first<lo0 else 0
                rseq=[(i,evaluate(historical_rows(ctx,i))) for i in range(first,t+1,5*MIN)];st.caption('Timeline de régimen histórico limitada a últimos 7 días de la ventana por rendimiento.')
            st.caption('Histórico reconstruido a cierre; universo fijo actual (sesgo de supervivencia pendiente). No es un registro de observaciones LIVE.')
        st.button('Actualizar')
        if page_name=='Overview':overview(ctx,t,flows)
        elif page_name=='Regime Intelligence':regime_page(r,rseq,ctx,t,tf,flows)
        elif page_name=='Market Flow':flow_page(flows,seq,assets,tf,ctx,t)
        else:
            st.subheader('Data Quality');st.json(status);rows=ctx.rows(t);st.dataframe(pd.DataFrame([{'TF':k,'V1.1 coverage %':rows[k].get('coverage_pct'),'V1.1 close UTC':utc(rows[k].get('close_ms')),'Flow coverage %':flows.get(k,{}).get('coverage_pct'),'Flow close UTC':utc(flows.get(k,{}).get('close_ms')),'Flow missing':len(flows.get(k,{}).get('missing_symbols',[])),'REST errors':len(flows.get(k,{}).get('errors',{}))} for k in TF]),hide_index=True,width='stretch')
            for k,v in flows.items():
                with st.expander(k+' · missing symbols / source'):st.json({x:v.get(x) for x in ['source','observed_ms','missing_symbols','errors','cohort']})
            st.caption('No se usa volumen aproximado para delta. V1.1 y flujo tienen coberturas independientes; 95% es umbral de investigación, no validación predictiva.')
    except (sqlite3.Error,OSError,ValueError,KeyError,TypeError) as e:st.error('Lectura / datos: '+str(e))

if hasattr(st,'fragment'):st.fragment(run_every=30)(page)()
else:st.caption('Actualización manual (Streamlit sin fragment).');page()
