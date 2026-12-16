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
from engine.live.data.event_performance_v13e import HORIZONS, measure, formation_candles, load_bars

p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--live-db',required=True);p.add_argument('--intelligence-db',required=True);p.add_argument('--flow-history');p.add_argument('--divergence-db');p.add_argument('--divergence-history-db');p.add_argument('--btc-bars',help='BTCUSDT 1m OHLCV, close_ms exclusive; default sibling bars_1m.csv.gz');args=p.parse_args()
st.set_page_config(page_title='Quant System · Intelligence V1.3-C',layout='wide')
GREEN='#35b798';RED='#ef6066';AMBER='#e3b35b';GRAY='#999fa7';WHITE='#e3e6ec';PANEL='#1a1d23'
st.markdown('''<style>
.stApp{background:#101318;color:#e3e6ec}.block-container{max-width:1510px;padding-top:1.8rem}.mi-card{background:#1a1d23;border:1px solid #353b45;border-radius:12px;padding:15px 18px;min-height:130px;margin-bottom:8px}.mi-k{font-size:11px;letter-spacing:.11em;color:#a4abb6;font-weight:700}.mi-v{font-size:31px;line-height:1.2;font-weight:750;margin:7px 0;letter-spacing:-.7px}.mi-d{font-size:12px;color:#a4abb6}.mi-title{font-size:30px;font-weight:800;letter-spacing:-.8px}.mi-strip{display:flex;height:22px;border-radius:4px;overflow:hidden;margin:10px 0}.mi-strip div{text-align:center;font-weight:700;font-size:12px;line-height:22px;color:white}.mi-phase{display:inline-block;padding:7px 12px;border-radius:5px;background:#272e38;margin:3px;font-size:12px}
.mi-overview-card{min-height:305px;display:flex;flex-direction:column;gap:2px}.mi-mini-distribution{height:43px;margin-top:7px}.mi-mini-strip{height:12px;display:flex;overflow:hidden;border-radius:4px;background:#303640}.mi-mini-legend{display:flex;justify-content:space-between;font-size:11px;margin-top:5px;font-weight:600}.mi-mini-label{color:#a4abb6;font-size:10px;letter-spacing:.03em;margin-top:5px}.mi-mini-svg{display:block;height:76px}.mi-mini-empty{height:76px;display:flex;align-items:center;justify-content:center;font-size:11px;color:#929aa6;border:1px dashed #353b45;border-radius:5px}.mi-empty-strip{height:31px}.mi-mini-source{font-size:10px;color:#929aa6;margin-bottom:7px}.mi-mini-foot{border-top:1px solid #353b45;padding-top:9px;font-size:11px;color:#a4abb6;margin-top:auto;line-height:1.5}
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
    d=load_flow(str(path),path.stat().st_mtime_ns)
    c=boundary(t,tf)
    r=d.loc[c].to_dict() if c in d.index else {}
    if r:
        r['close_ms']=c
    seq=[(int(i),v.to_dict()) for i,v in d.loc[(d.index>=start)&(d.index<=t)].iterrows()]
    return r,seq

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

# V1.3.1: compact read-only charts, independent selectors, no synthetic values.
def mini_context(ctx,tf,t,key,n=24):
    end=boundary(t-ctx.settle,tf);step=TF[tf]*MIN
    grid=list(range(end-(n-1)*step,end+1,step));values=[]
    from bisect import bisect_right
    for c in grid:
        raw=ctx.frames.get(tf,{}).get(c);r={}
        if raw is not None:
            if ctx.observed:
                i=bisect_right(raw[0],t)-1
                if i>=0:r=raw[1][i]
            else:r=raw
        values.append(num(r.get(key)) if not r.get('pilot') else None)
    source='Snapshots observados' if ctx.observed else 'Histórico reconstruido'
    # Warmup chart can use the series already present in the exact current snapshot.
    # Never mix reconstructed points with observed revisions in the same line.
    if ctx.observed and sum(v is not None for v in values)<2:
        r=ctx.at(tf,t);series={}
        if not r.get('pilot'):
            for p in r.get('series',[]):
                c=num(p.get('close_ms'))
                if c is not None and c in grid:series[int(c)]=num(p.get(key))
        if sum(v is not None for v in series.values())>sum(v is not None for v in values):
            values=[series.get(c) for c in grid];source='Reconstruido al observar el cierre'
    return values,source


def mini_flow(tf,t,mode,status,n=12):
    settle=int(status.get('settle',90))*1000 if mode=='LIVE' else 0
    end=boundary(t-settle,tf);step=TF[tf]*MIN;start=end-(n-1)*step
    grid=range(start,end+1,step);rows={}
    if mode=='LIVE':
        age=t-num(status.get('heartbeat_ms',0)) if num(status.get('heartbeat_ms')) is not None else float('inf')
        if not status or status.get('pilot') or age>180000 or age<0:return [None]*n,'Snapshots LIVE no disponibles'
        path=Path(args.intelligence_db)
        if path.is_file():
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=5)) as db:
                for c,o,p in db.execute('SELECT close_ms,observed_ms,payload FROM flow WHERE tf=? AND close_ms BETWEEN ? AND ? AND observed_ms<=? ORDER BY close_ms,observed_ms',(tf,start,end,t)):
                    rows[c]=json.loads(p)
        source='Snapshots observados'
    else:
        _,seq=historical_flow(tf,t,start);rows=dict(seq);source='Histórico reconstruido'
    return [flow_pressure(rows.get(c,{})) for c in grid],source


def mini_svg(values,kind='line',c=WHITE,domain=None,reference=None):
    # SVG without JS or extra dependencies. Empty time slots are real gaps.
    v=[num(x) for x in values];finite=[x for x in v if x is not None]
    if not finite:return '<div class="mi-mini-empty">Sin muestras válidas</div>'
    w,h=300,76;left,right,top,bottom=5,295,7,69
    lo,hi=domain if domain is not None else (min(finite),max(finite))
    if kind=='bar':
        m=max(5,max(abs(x) for x in finite));lo,hi=-m,m;reference=0
    if hi==lo:lo-=max(abs(lo)*.001,1e-6);hi+=max(abs(hi)*.001,1e-6)
    def y(x):return bottom-(x-lo)/(hi-lo)*(bottom-top)
    def x(i):return left+(right-left)*i/max(1,len(v)-1)
    pieces=[]
    if reference is not None:
        pieces.append(f'<line x1="{left}" x2="{right}" y1="{y(reference):.2f}" y2="{y(reference):.2f}" stroke="#626a76" stroke-width=".8" stroke-dasharray="3 4"/>')
    if kind=='bar':
        width=(right-left)/max(1,len(v));zero=y(0)
        for i,a in enumerate(v):
            if a is None:continue
            pos=left+(i+.5)*width;yy=y(a);height=max(1,abs(yy-zero));fill=color(a)
            pieces.append(f'<rect x="{pos-width*.34:.2f}" y="{min(yy,zero):.2f}" width="{width*.68:.2f}" height="{height:.2f}" rx="1.6" fill="{fill}"><title>{esc(fmt(a,"%",signed=True))}</title></rect>')
    else:
        group=[]
        def flush():
            if len(group)>1:pieces.append('<polyline points="'+' '.join(f'{a:.2f},{b:.2f}' for a,b in group)+f'" stroke="{c}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" fill="none"/>')
            elif group:pieces.append(f'<circle cx="{group[0][0]:.2f}" cy="{group[0][1]:.2f}" r="2.5" fill="{c}"/>')
        for i,a in enumerate(v):
            if a is None:flush();group=[]
            else:group.append((x(i),y(a)))
        flush()
        if v[-1] is not None:pieces.append(f'<circle cx="{x(len(v)-1):.2f}" cy="{y(v[-1]):.2f}" r="2.5" fill="{c}"/>')
    return f'<svg class="mi-mini-svg" viewBox="0 0 {w} {h}" width="100%" height="76" role="img" aria-label="Serie temporal de cierres">'+''.join(pieces)+'</svg>'


def mini_strip(values,labels,colors):
    v=[num(x) for x in values]
    if any(x is None or x<0 for x in v) or sum(v)<=0:return '<div class="mi-mini-empty mi-empty-strip">Distribución N/D</div>'
    total=sum(v);segments=''.join(f'<span style="width:{100*x/total:.5f}%;background:{c}"></span>' for x,c in zip(v,colors))
    legend=''.join(f'<span style="color:{c}">{esc(l)}</span>' for l,c in zip(labels,colors))
    return f'<div class="mi-mini-strip">{segments}</div><div class="mi-mini-legend">{legend}</div>'


def overview_card(title,value,description,c,chart_label,chart,foot,source,strip=''):
    return (f'<div class="mi-card mi-overview-card"><div class="mi-k">{esc(title)}</div>'
            f'<div class="mi-v" style="color:{c}">{esc(value)}</div><div class="mi-d">{esc(description)}</div>'
            f'<div class="mi-mini-distribution">{strip}</div><div class="mi-mini-label">{esc(chart_label)}</div>{chart}'
            f'<div class="mi-mini-source">{esc(source)}</div><div class="mi-mini-foot">{esc(foot)}</div></div>')


def overview(ctx,t,flows,mode,status):
    cols=st.columns(3);bt=cols[0].selectbox('BTC Regime',list(TF),index=3,key='ov_b');br=cols[1].selectbox('Market Breadth',list(TF),index=2,key='ov_r');fl=cols[2].selectbox('Market Flow',list(TF),index=4,key='ov_f');rows=ctx.rows(t)
    rb=rows[bt];rr=rows[br];rf=rows[fl];flow=flows.get(fl,{})
    bv,bs=mini_context(ctx,bt,t,'btc_price');rv,rs=mini_context(ctx,br,t,'breadth');fv,fs=mini_flow(fl,t,mode,status)
    btc_color=color(rb.get('return_pct'));breadth_value=num(rr.get('breadth'));bc=color(breadth_value-50 if breadth_value is not None else None);pressure=flow_pressure(flow)
    counts=[num(rr.get(k)) for k in ('positive_symbols','flat_symbols','negative_symbols')];total=num(rr.get('valid_symbols'))
    breadth_strip=mini_strip(counts,[fmt(counts[0],digits=0)+' ↑',fmt(counts[1],digits=0)+' =',fmt(counts[2],digits=0)+' ↓'],[GREEN,GRAY,RED]) if breadth_value is not None and total is not None and all(x is not None for x in counts) and sum(counts)==total else mini_strip([None],[],[])
    buy=num(flow.get('buy_share_pct')) if pressure is not None else None
    flow_strip=mini_strip([buy,100-buy],[fmt(buy,'%')+' buy',fmt(100-buy,'%')+' sell'],[GREEN,RED]) if buy is not None and 0<=buy<=100 else mini_strip([None],[],[])
    summaries=' · '.join(k+' '+fmt(rows[k].get('return_pct'),'%',signed=True) for k in ('1h','4h','1D'))
    panels=[overview_card('BTC REGIME · '+bt,fmt(rb.get('return_pct'),'%',signed=True),'BTC 24h '+fmt(rb.get('btc_return_24h'),'%',signed=True),btc_color,'BTC · últimos 24 cierres',mini_svg(bv,c=btc_color),summaries+' · '+utc(rb.get('close_ms')),bs),
        overview_card('MARKET BREADTH · '+br,fmt(breadth_value,'%'),'Símbolos positivos · universo Flow',bc,'Breadth % · últimos 24 cierres',mini_svg(rv,c=bc,domain=(0,100),reference=50),'Cobertura '+fmt(rr.get('coverage_pct'),'%')+' · Δ '+fmt(rr.get('breadth_delta_pp'),' pp',signed=True)+' · '+utc(rr.get('close_ms')),rs,breadth_strip),
        overview_card('MARKET FLOW · '+fl,fmt(rf.get('median_relative_volume'),'×'),'Volumen relativo · presión '+fmt(pressure,'%',signed=True),color(pressure),'Taker pressure % · últimos 12 cierres',mini_svg(fv,kind='bar'),'Delta '+fmt(num(flow.get('delta_quote'))/1e6 if pressure is not None and num(flow.get('delta_quote')) is not None else None,' M USDT',signed=True)+' · '+utc(flow.get('close_ms')),fs,flow_strip)]
    for col,panel in zip(cols,panels):col.markdown(panel,unsafe_allow_html=True)
    table=[]
    for tf,r in rows.items():
        f=frame_context(r);v=flows.get(tf,{});table.append({'TF':tf,'BTC %':f['btc'],'Breadth %':f['breadth'],'RV ×':f['volume'],'Regime V1.2':f['state'],'Taker pressure %':flow_pressure(v),'Coverage %':f['coverage'],'Close UTC':utc(r.get('close_ms'))})
    st.dataframe(pd.DataFrame(table),hide_index=True,width='stretch');st.caption('Mini gráficos: espacios vacíos = cierres sin datos válidos; no se sustituye el cierre actual. RV mide volumen relativo; taker pressure mide agresión real. V1.2 permanece disponible en su archivo original.')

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

@st.cache_data(show_spinner=False)
def load_inspector_bars(path,stamp):
    return load_bars(path)


def inspector_bars():
    path=Path(args.btc_bars) if args.btc_bars else Path(args.run).resolve().parent/'bars_1m.csv.gz'
    if not path.is_file():return None
    return load_inspector_bars(str(path),path.stat().st_mtime_ns)


def event_performance(e,bars,t):
    st.subheader('Event Performance Inspector')
    st.caption('Resultados brutos direccionales, no backtest de ejecución. MFE/MAE desde la entrada simulada, no desde el extremo ni desde la confirmación. Para LIVE se exige registro efectivo; para reconstruido se aproxima disponibilidad al cierre.')
    if bars is None:
        st.info('No está disponible el archivo BTC 1m. Usá --btc-bars con la ruta al histórico.');return
    a,b=st.columns(2);h=a.selectbox('Horizonte de evaluación (min)',list(HORIZONS),index=5,key='event_perf_h');delay=b.selectbox('Latencia adicional simulada (s)',[0,30,60,120,300],index=0,key='event_perf_delay')
    res=measure(bars,e,t,delay);row=next(r for r in res['rows'] if r['horizon_min']==h)
    st.caption('Decisión: '+utc(res['decision_ms'])+' · entrada: '+utc(res['entry_ms'])+' · precio open 1m: '+fmt(res['entry_price'])+' · salida: '+utc(row['exit_ms']))
    cards([('MFE',fmt(row['mfe_pct'],'%',signed=True),'Excursión favorable bruta',GREEN),('MAE',fmt(row['mae_pct'],'%',signed=True),'Excursión adversa bruta',RED),('RETORNO '+str(h)+'m',fmt(row['return_pct'],'%',signed=True),'Direccional bruto · '+row['state'],color(row['return_pct']))])
    if row['state']!='OK':st.info('Horizonte pendiente o velas 1m faltantes. No se completa con valores parciales. El histórico BTC no cubre las fechas LIVE posteriores al archivo.')
    entry=res['entry_ms'];end=entry+h*MIN;start=entry-30*MIN
    # Candles at open time: show only fully closed 1m bars as of UI cutoff.
    d=bars.loc[(bars.close_ms>start)&(bars.close_ms<=min(end,t))].set_index('close_ms').reindex(range(start+MIN,min(end,t)//MIN*MIN+1,MIN))
    if d.close.notna().any():
        x=pd.to_datetime(d.index-MIN,unit='ms',utc=True);fig=go.Figure(go.Candlestick(x=x,open=d.open,high=d.high,low=d.low,close=d.close,name='BTC 1m',increasing_line_color=GREEN,decreasing_line_color=RED))
        def dt(z):return pd.to_datetime(z,unit='ms',utc=True).to_pydatetime()
        fig.add_vrect(x0=dt(entry),x1=dt(min(end,t)) if t>=entry else dt(entry),fillcolor='#648abf',opacity=.08,line_width=0)
        for label,z,c in [('Confirmación',e['confirmation_ms'],GRAY),('Disponible',e['available_ms'],AMBER),('Entrada',entry,GREEN)]:
            if start<=z<=min(end,t):
                fig.add_vline(x=dt(z),line_color=c,line_dash='dot');fig.add_annotation(x=dt(z),y=1,yref='paper',text=label,showarrow=False,font=dict(color=c,size=10),yshift=12 if label=='Confirmación' else -12 if label=='Disponible' else 0)
        if res['entry_price'] is not None:
            fig.add_hline(y=res['entry_price'],line_color=GRAY,line_dash='dash',annotation_text='Entrada')
            if row['state']=='OK':
                sign=1 if e['side']=='BULLISH' else -1
                for k,c in [('mfe_pct',GREEN),('mae_pct',RED)]:fig.add_hline(y=res['entry_price']*(1+sign*row[k]/100),line_color=c,line_dash='dot',annotation_text=k.split('_')[0].upper())
        fig.update_layout(xaxis_rangeslider_visible=False);plot(fig,'event_perf_candles',460)
    st.dataframe(pd.DataFrame([{'Horizonte (min)':r['horizon_min'],'Salida UTC':utc(r['exit_ms']),'MFE %':r['mfe_pct'],'MAE %':r['mae_pct'],'Retorno bruto %':r['return_pct'],'Estado':r['state']} for r in res['rows']]),hide_index=True,width='stretch')
    st.caption('Entrada: primer open de minuto estrictamente posterior a decisión + latencia; salida: close al horizonte. Sin comisiones, slippage ni funding. No se presupone el orden intravela de high/low. Solo velas cerradas hasta el corte seleccionado.')

def divergence_page(tf,start,t,mode):
    st.subheader('Market Divergence & Exhaustion Intelligence')
    st.caption('Extremos de cierres BTC (2 velas a cada lado), comparados con Breadth y CVD en los mismos instantes. Candidatos descriptivos, no señales de ejecución.')
    path=args.divergence_db if mode=='LIVE' else args.divergence_history_db
    if not path or not Path(path).is_file():
        st.info('Base de divergencias aún no disponible. Iniciar el detector independiente o reconstruir el histórico.');return
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=5)) as db:
        row=db.execute('SELECT payload FROM status WHERE id=1').fetchone();status=json.loads(row[0]) if row else {}
        if status.get('mode')!=mode:
            st.warning('La base corresponde a otro modo.');return
        if mode=='LIVE' and (status.get('state')!='OK' or not 0<=int(time.time()*1000)-status.get('heartbeat_ms',0)<=180000):st.warning('Detector no actualizado o fuentes no disponibles; se muestran solo eventos guardados, no contexto vigente.')
        if mode=='HISTORICAL' and status.get('state')!='COMPLETE':st.warning('Reconstrucción no confirmada como completa.')
        # Restrict observed LIVE records to their actual registration time.
        sql='SELECT payload FROM events WHERE tf=? AND available_ms BETWEEN ? AND ?';params=[tf,start,t]
        if mode=='LIVE':sql+=' AND recorded_ms<=?';params.append(t)
        events=[json.loads(x[0]) for x in db.execute(sql+' ORDER BY available_ms DESC',params)]
    q=status.get('frames',{}).get(tf,{})
    cards([('BULLISH CANDIDATES',str(sum(e['side']=='BULLISH' for e in events)),'Ventana elegida',GREEN),('BEARISH CANDIDATES',str(sum(e['side']=='BEARISH' for e in events)),'Ventana elegida',RED),('DUAL EVIDENCE',str(sum(e['evidence']=='CVD + BREADTH' for e in events)),'CVD y Breadth',AMBER),('VALID PAIRS',str(q.get('valid_pairs','N/D')),'Último escaneo, no ventana UI',WHITE)])
    st.caption('Último par válido: '+utc(q.get('latest_pair_ms'))+' · estado '+str(status.get('state','N/D'))+' · '+tf)
    side=st.selectbox('Dirección',['Todas','BULLISH','BEARISH'],key='div_side');ev=st.selectbox('Evidencia',['Todas','CVD + BREADTH','CVD','BREADTH'],key='div_evidence')
    events=[e for e in events if (side=='Todas' or e['side']==side) and (ev=='Todas' or e['evidence']==ev)]
    if not events:
        st.info('No hay candidatos que cumplan los criterios en esta ventana. Un par válido no implica una divergencia.');return
    st.dataframe(pd.DataFrame([{'Disponible UTC':utc(e['available_ms']),'Registrado UTC':utc(e['recorded_ms']),'Dirección':e['side'],'Evidencia':e['evidence'],'BTC Δ %':e['price_change_pct'],'Breadth Δ pp':e['breadth_change_pp'],'CVD Δ M USDT':e['cvd_change_usdt']/1e6,'Presión entre extremos %':e['span_pressure_pct'],'Origen':e['origin']} for e in events]),hide_index=True,width='stretch')
    ids={e['event_id']:e for e in events};key=st.selectbox('Inspeccionar candidato',list(ids),format_func=lambda k:utc(ids[k]['available_ms'])+' · '+ids[k]['side']+' · '+ids[k]['evidence'],key='div_event');e=ids[key]
    st.markdown(card(e['side']+' DIVERGENCE CANDIDATE',e['evidence'],'Confirmado geométricamente '+utc(e['confirmation_ms'])+' · disponible '+utc(e['available_ms']),GREEN if e['side']=='BULLISH' else RED),unsafe_allow_html=True)
    pts=e['points'];x=pd.to_datetime([p['close_ms'] for p in pts],unit='ms',utc=True);pmap={p['close_ms']:p for p in pts};ends=[e['pivot1_ms'],e['pivot2_ms']];px=pd.to_datetime(ends,unit='ms',utc=True)
    bars=inspector_bars();formation=formation_candles(bars,e,t) if bars is not None else None
    use_candles=formation is not None and formation.close.notna().all() and np.allclose(formation.close.to_numpy(),[p['btc_price'] for p in pts],rtol=1e-6,atol=.01)
    fig=make_subplots(rows=3,cols=1,shared_xaxes=True,vertical_spacing=.08,subplot_titles=('BTC OHLC · cierre UTC' if use_candles else 'BTC close · OHLC no disponible','Market CVD · M USDT / segmento local','Market Breadth · % positivos'))
    if use_candles:fig.add_trace(go.Candlestick(x=x,open=formation.open,high=formation.high,low=formation.low,close=formation.close,name='BTC '+tf,increasing_line_color=GREEN,decreasing_line_color=RED),row=1,col=1)
    for i,k,c,scale in [(1,'btc_price',WHITE,1),(2,'cvd',GREEN,1e6),(3,'breadth',AMBER,1)]:
        if i!=1 or not use_candles:fig.add_trace(go.Scatter(x=x,y=[p[k]/scale for p in pts],name=k,line=dict(color=c),connectgaps=False),row=i,col=1)
        evidence=i==1 or (i==2 and 'CVD' in e['evidence']) or (i==3 and 'BREADTH' in e['evidence'])
        fig.add_trace(go.Scatter(x=px,y=[pmap[z][k]/scale for z in ends],mode='lines+markers',showlegend=False,line=dict(color=(GREEN if e['side']=='BULLISH' else RED) if evidence else GRAY,dash='dash',width=2)),row=i,col=1)
    fig.add_vline(x=pd.to_datetime(e['confirmation_ms'],unit='ms',utc=True).to_pydatetime(),line_dash='dot',line_color=GRAY)
    fig.update_xaxes(rangeslider_visible=False);plot(fig,'divergence_event',650)
    cards([('BTC CHANGE',fmt(e['price_change_pct'],'%',signed=True),'Entre extremos',color(e['price_change_pct'])),('BREADTH CHANGE',fmt(e['breadth_change_pp'],' pp',signed=True),'Entre extremos',color(e['breadth_change_pp'])),('CVD CHANGE',fmt(e['cvd_change_usdt']/1e6,' M',signed=True),'USDT entre extremos',color(e['cvd_change_usdt']))])
    st.caption('CVD local desde cero antes del primer punto; se exige misma cohorte de Flow. Breadth exige igual conteo válido pero no se conoce la identidad exacta de sus integrantes. Umbrales exploratorios: BTC 0,10%, Breadth 5 pp, flujo neto 1% del volumen entre extremos. No se ha validado una reversión ni ventaja económica.')
    event_performance(e,bars,t)
    with st.expander('Auditoría del evento'):st.json({k:v for k,v in e.items() if k!='points'})

def page():
    st.markdown('<div class="mi-title">QUANT SYSTEM</div><div class="mi-d">UNIVERSAL MARKET INTELLIGENCE V1.3-E.1 · EVENT INSPECTOR · RESEARCH ONLY</div>',unsafe_allow_html=True)
    page_name=st.radio('Módulo',['Overview','Regime Intelligence','Market Flow','Market Divergence','Data Quality'],horizontal=True);mode=st.radio('Modo',['LIVE','HISTORICAL'],horizontal=True);cols=st.columns(2);tf=cols[0].selectbox('Temporalidad',list(TF),index=3);days=cols[1].selectbox('Ventana (días)',[1,3,7,15,30,60,102],index=0);now=int(time.time()*1000);status={};assets={};t=now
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
        if page_name=='Overview':overview(ctx,t,flows,mode,status)
        elif page_name=='Regime Intelligence':regime_page(r,rseq,ctx,t,tf,flows)
        elif page_name=='Market Flow':flow_page(flows,seq,assets,tf,ctx,t)
        elif page_name=='Market Divergence':divergence_page(tf,start,t,mode)
        else:
            st.subheader('Data Quality');st.json(status);rows=ctx.rows(t);st.dataframe(pd.DataFrame([{'TF':k,'V1.1 coverage %':rows[k].get('coverage_pct'),'V1.1 close UTC':utc(rows[k].get('close_ms')),'Flow coverage %':flows.get(k,{}).get('coverage_pct'),'Flow close UTC':utc(flows.get(k,{}).get('close_ms')),'Flow missing':len(flows.get(k,{}).get('missing_symbols',[])),'REST errors':len(flows.get(k,{}).get('errors',{}))} for k in TF]),hide_index=True,width='stretch')
            for k,v in flows.items():
                with st.expander(k+' · missing symbols / source'):st.json({x:v.get(x) for x in ['source','observed_ms','missing_symbols','errors','cohort']})
            st.caption('No se usa volumen aproximado para delta. V1.1 y flujo tienen coberturas independientes; 95% es umbral de investigación, no validación predictiva.')
    except (sqlite3.Error,OSError,ValueError,KeyError,TypeError) as e:st.error('Lectura / datos: '+str(e))

if hasattr(st,'fragment'):st.fragment(run_every=30)(page)()
else:st.caption('Actualización manual (Streamlit sin fragment).');page()
