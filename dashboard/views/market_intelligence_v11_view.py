"""Quant System dark overview; read-only historical files and LIVE SQLite."""
import argparse, html, json, math, sqlite3, time
from pathlib import Path
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from engine.live.data.market_intelligence_v1 import TF, asof_snapshot
from engine.live.data.market_intelligence_live_v11 import boundary

p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--live-db',required=True);args=p.parse_args()
st.set_page_config(page_title='Quant System · Market Intelligence',layout='wide')
st.markdown('''<style>
.stApp {background:#101214;color:#e8e8e8} .block-container {max-width:1440px;padding-top:2rem;padding-bottom:2rem} 
.mi-card {background:#1a1c1f;border:1px solid #393b40;border-radius:10px;padding:17px 18px;min-height:310px;box-sizing:border-box}
.mi-label {font-size:12px;color:#a9adb4;letter-spacing:.065em;font-weight:600}.mi-status {font-size:16px;font-weight:700;margin:8px 0 3px}.mi-num {font-size:34px;font-weight:700;letter-spacing:-1px;line-height:1.15}.mi-sub {font-size:12px;color:#b5b8be;margin:4px 0}.mi-foot {font-size:12px;color:#b5b8be;line-height:1.8}.mi-chart {height:89px;margin:9px 0 5px}.mi-strip {height:15px;border-radius:4px;overflow:hidden;display:flex;margin:14px 0 5px}.mi-row {display:flex;justify-content:space-between;gap:10px}.mi-global {min-height:0;margin:12px 0;padding:16px 18px}.mi-line {border-bottom:1px solid #34373b;padding:12px 0;display:flex;justify-content:space-between;gap:15px}.mi-small {font-size:11px;color:#999fa7}.mi-head {font-size:30px;font-weight:800;letter-spacing:-1px;margin:0}.mi-legend {font-size:12px;color:#b5b8be}
</style>''',unsafe_allow_html=True)
RED='#ef6066'; GREEN='#35b798'; GRAY='#a4a9b0'; AMBER='#e3b35b'; WHITE='#e3e6e8'
COLORS={'BEARISH EXPANSION':RED,'BULLISH EXPANSION':GREEN,'BEARISH RECOVERY':AMBER,'MIXED / TRANSITION':GRAY}
def finite(x):
    try:return math.isfinite(float(x))
    except (ValueError,TypeError):return False
def fmt(x,suffix='%',signed=False,digits=2): return (f'{float(x):+.{digits}f}' if signed else f'{float(x):.{digits}f}')+suffix if finite(x) else 'N/D'
def esc(x):return html.escape(str(x))
def utc(t):return str(pd.to_datetime(int(t),unit='ms',utc=True))[:16]+' UTC' if finite(t) else 'N/D'
def color(x):return GREEN if finite(x) and x>0 else RED if finite(x) and x<0 else GRAY
def spark(seq,key,kind='line',col=WHITE):
    v=[r.get(key) for r in seq]; ok=[float(x) for x in v if finite(x)]; w,h=300,79
    if not ok:return '<div class="mi-chart mi-small">Serie no disponible</div>'
    lo,hi=min(ok),max(ok); span=max(hi-lo,1e-9); x=lambda i:4+(w-8)*i/max(1,len(v)-1); y=lambda a: h-5-(h-10)*(float(a)-lo)/span
    if kind=='bar':
        maxv=max(max(ok),1e-9); bw=max(2,(w-8)/max(1,len(v))*.68); parts=[]
        for i,a in enumerate(v):
            if finite(a):
                height=max(1,(h-10)*max(0,float(a))/maxv);parts.append(f'<rect x="{x(i):.1f}" y="{h-height:.1f}" width="{bw:.1f}" height="{height:.1f}" rx="2" fill="{col}" opacity=".8"/>')
        path=''.join(parts)
    else:
        points=[]; paths=[]
        for i,a in enumerate(v):
            if finite(a):points.append(f'{x(i):.1f},{y(a):.1f}')
            elif points:paths.append(points);points=[]
        if points:paths.append(points)
        path=''.join(f'<polyline points="{" ".join(seg)}" fill="none" stroke="{col}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>' for seg in paths if len(seg)>1)
        if len(ok)==1:path+=f'<circle cx="{x(next(i for i,a in enumerate(v) if finite(a))):.1f}" cy="{y(ok[0]):.1f}" r="3" fill="{col}"/>'
    return f'<div class="mi-chart"><svg viewBox="0 0 {w} {h}" width="100%" height="88" preserveAspectRatio="none">{path}</svg></div>'
def chip(r,tf):
    return f'<div class="mi-small">{esc(tf)} · {esc(utc(r.get("close_ms")))}</div>'
def card_btc(r,tf):
    ret=r.get('return_pct'); rolling=r.get('btc_return_24h'); c=color(ret); status='BULLISH' if finite(ret) and ret>0 else 'BEARISH' if finite(ret) and ret<0 else 'NEUTRAL' if finite(ret) else 'N/D'
    return f'''<div class="mi-card"><div class="mi-label">BTC REGIME</div><div class="mi-status" style="color:{c}">{status}</div><div class="mi-num" style="color:{c}">{fmt(ret,signed=True)}</div><div class="mi-sub">Retorno de vela {esc(tf)}</div>{spark(r.get('series',[]),'btc_price',col=c)}<div class="mi-foot">1h: {fmt(r.get('btc_return_1h'),signed=True)} · 4h: {fmt(r.get('btc_return_4h'),signed=True)}<br>24h: {fmt(rolling,signed=True)} · 7d: {fmt(r.get('btc_return_7d'),signed=True)}</div>{chip(r,tf)}<div class="mi-small">Móviles al cierre {esc(utc(r.get('btc_rolling_close_ms',r.get('close_ms'))))}</div></div>'''
def card_breadth(r,tf):
    v=r.get('breadth'); directional=not finite(v) and finite(r.get('directional_breadth'));v=r.get('directional_breadth') if directional else v; c=GREEN if finite(v) and v>=50 else RED if finite(v) else GRAY
    status='BROAD EXPANSION' if finite(v) and v>=70 else 'BROAD WEAKNESS' if finite(v) and v<30 else 'MIXED / HEALTHY' if finite(v) else 'N/D'
    total=r.get('directional_valid_symbols') if directional else r.get('valid_symbols'); vals=[r.get(k) for k in (('directional_positive','directional_negative','directional_flat') if directional else ('positive_symbols','negative_symbols','flat_symbols'))]; bar='<div class="mi-chart mi-small">Cobertura insuficiente</div>'
    if finite(v) and finite(total) and total>0 and all(finite(z) for z in vals):
        bar='<div class="mi-chart"><div class="mi-strip">'+''.join(f'<span style="width:{100*float(z)/total:.3f}%;background:{col}"></span>' for z,col in zip(vals,[GREEN,RED,GRAY]))+'</div>'+f'<div class="mi-row mi-sub"><span style="color:{GREEN}">{int(vals[0])} ↑</span><span>{int(vals[2])} =</span><span style="color:{RED}">{int(vals[1])} ↓</span></div></div>'
    return f'''<div class="mi-card"><div class="mi-label">MARKET BREADTH</div><div class="mi-status" style="color:{c}">{status}</div><div class="mi-num">{fmt(v)}</div><div class="mi-sub">Símbolos positivos {'· solo retorno' if directional else '· universo Flow'}</div>{bar}<div class="mi-foot">Cobertura: {esc(total if total is not None else 'N/D')} / {esc(r.get('configured_symbols','N/D'))}<br>Delta: {fmt(r.get('breadth_delta_pp'),' pp',True)} · excl. BTC: {fmt(r.get('breadth_ex_btc'))}</div>{chip(r,tf)}</div>'''
def card_flow(r,tf):
    rv=r.get('median_relative_volume'); weakness=r.get('negative_high_volume_pct'); lead=r.get('median_return_pct');c=color(lead);status='NEGATIVE FLOW' if finite(lead) and lead<0 else 'POSITIVE FLOW' if finite(lead) and lead>0 else 'MIXED' if finite(lead) else 'N/D'
    return f'''<div class="mi-card"><div class="mi-label">MARKET FLOW</div><div class="mi-status" style="color:{c}">{status}</div><div class="mi-num">{fmt(rv,'×')}</div><div class="mi-sub">Volumen relativo mediano · 42 velas</div>{spark(r.get('series',[]),'median_relative_volume','bar',c)}<div class="mi-foot">Debilidad ranking: {fmt(r.get('high_volume_weakness_pct'))}<br>Negativos RV ≥1,5×: {fmt(weakness)} · retorno mediano: {fmt(lead,signed=True)}</div>{chip(r,tf)}</div>'''

def read_live(tf,t):
    if not Path(args.live_db).exists():return {}
    try:
        with sqlite3.connect(Path(args.live_db).resolve().as_uri()+'?mode=ro',uri=True,timeout=3) as db:
            x=db.execute('SELECT payload FROM snapshots WHERE tf=? AND close_ms=? ORDER BY observed_ms DESC LIMIT 1',(tf,t)).fetchone()
            return json.loads(x[0]) if x else {}
    except sqlite3.Error:return {}
def status():
    try:
        with sqlite3.connect(Path(args.live_db).resolve().as_uri()+'?mode=ro',uri=True,timeout=3) as db:
            x=db.execute('SELECT payload FROM status WHERE id=1').fetchone();return json.loads(x[0]) if x else {}
    except sqlite3.Error:return {}
def live_timeline(t):
    try:
        with sqlite3.connect(Path(args.live_db).resolve().as_uri()+'?mode=ro',uri=True,timeout=3) as db:
            rows=db.execute('SELECT s.payload FROM snapshots s JOIN (SELECT close_ms,max(observed_ms) obs FROM snapshots WHERE tf=\'1h\' AND close_ms<=? GROUP BY close_ms ORDER BY close_ms DESC LIMIT 2448) a ON s.close_ms=a.close_ms AND s.observed_ms=a.obs WHERE s.tf=\'1h\' ORDER BY s.close_ms',(t,)).fetchall()
        return pd.DataFrame([json.loads(x[0]) for x in rows])
    except sqlite3.Error:return pd.DataFrame()
@st.cache_data
def read_hist(path,stamp):return pd.read_csv(path).set_index('close_ms')
def history(tf):
    q=Path(args.run)/f'{tf}.csv.gz';return read_hist(str(q),q.stat().st_mtime_ns)
def historical_row(tf,t):
    f=history(tf); r=asof_snapshot(f,t,tf) or {}
    if r:
        b=boundary(t,tf);r['close_ms']=b
        r['series']=f.loc[:b].tail(24).reset_index().to_dict('records')
    return r
st.markdown('<div class="mi-head">QUANT SYSTEM</div><div class="mi-sub">Market Intelligence & Strategy Engine · Universal V1.1 / research only</div>',unsafe_allow_html=True)
mode=st.radio('Modo',['LIVE','HISTORICAL'],horizontal=True)
cs=st.columns(3); bt=cs[0].selectbox('BTC Regime',list(TF),index=4);br=cs[1].selectbox('Market Breadth',list(TF),index=3);fl=cs[2].selectbox('Market Flow',list(TF),index=2)
if mode=='LIVE':
    st.button('Actualizar snapshots')
    state=status();now=int(time.time()*1000);t=now-int(state.get('settle',75))*1000
    cache={tf:read_live(tf,boundary(t,tf)) for tf in set([bt,br,fl,'1h','5m'])}
    if not state:st.warning('Servicio LIVE todavía no iniciado. No se sustituyen datos faltantes por históricos.')
    else:
        age=(now-state.get('heartbeat_ms',0))/1000
        st.caption(f"Servicio: {state.get('state')} · universo {state.get('universe','N/D')} · heartbeat hace {age:.0f}s · consulta UTC {utc(now)}")
        if state.get('pilot'):st.warning('PILOTO: universo reducido, no representa todo el mercado.')
        if age>180:st.warning('Heartbeat desactualizado: comprobar proceso LIVE. Las velas antiguas no habilitan estrategias.')
    timeline=live_timeline(t)
    if len(timeline)<2 and cache['1h']:
        timeline=pd.DataFrame(cache['1h'].get('series',[]));timeline['global_regime']='UNKNOWN / reconstructed chart'
        if not timeline.empty: timeline.loc[timeline.close_ms==cache['1h'].get('close_ms'),'global_regime']=cache['1h'].get('global_regime','UNKNOWN')
    st.caption('Mini gráficos reconstruidos de velas cerradas disponibles al observar el snapshot. No equivalen a snapshots observados en tiempo real antes de iniciar el servicio.')
else:
    root=Path(args.run); meta=json.loads((root/'manifest.json').read_text());lo=pd.to_datetime(meta['btc_start_ms'],unit='ms',utc=True).date();hi=pd.to_datetime(meta['btc_end_ms']-1,unit='ms',utc=True).date()
    a,b=st.columns(2); date=a.date_input('Fecha UTC',hi,min_value=lo,max_value=hi); clock=b.time_input('Hora UTC',pd.Timestamp('23:55').time());t=int(pd.Timestamp.combine(date,clock).tz_localize('UTC').timestamp()*1000)
    cache={tf:historical_row(tf,t) for tf in set([bt,br,fl,'1h','5m'])};timeline=history('1h').loc[:t].reset_index();state={}
    st.caption('Histórico reconstruido; no equivale a observaciones LIVE registradas en esas fechas.')
cols=st.columns(3)
for c,html_card in zip(cols,[card_btc(cache[bt],bt),card_breadth(cache[br],br),card_flow(cache[fl],fl)]):c.markdown(html_card,unsafe_allow_html=True)
g=cache['1h'];reg=g.get('global_regime','UNKNOWN / insufficient context');c=COLORS.get(reg,GRAY)
st.markdown(f'<div class="mi-card mi-global"><div class="mi-label">GLOBAL MARKET REGIME · 1h</div><div class="mi-status" style="color:{c};font-size:21px">{esc(reg)}</div><div class="mi-sub">BTC 24h {fmt(g.get("btc_return_24h"),signed=True)} · Breadth {fmt(g.get("breadth"))} · debilidad con volumen {fmt(g.get("negative_high_volume_pct"))} · {esc(utc(g.get("close_ms")))}</div><div class="mi-small">Clasificación experimental, no autorización operativa.</div></div>',unsafe_allow_html=True)
st.markdown('**Evolución del régimen de mercado**')
if not timeline.empty and {'close_ms','btc_price'}<=set(timeline.columns):
    f=timeline.sort_values('close_ms').copy();f['date']=pd.to_datetime(f.close_ms,unit='ms',utc=True);f['global_regime']=f.get('global_regime','UNKNOWN');plot=f.set_index('date').btc_price.asfreq('1h');fig=go.Figure(go.Scatter(x=plot.index,y=plot,mode='lines',line=dict(color=WHITE,width=2),name='BTCUSDT',connectgaps=False))
    # Group contiguous periods only; do not shade gaps as known regime.
    groups=(f.global_regime.ne(f.global_regime.shift())|f.close_ms.diff().ne(3600000)).cumsum()
    for _,a in f.groupby(groups):
        col=COLORS.get(a.global_regime.iloc[0]);
        if col:fig.add_vrect(x0=a.date.iloc[0],x1=min(a.date.iloc[-1]+pd.Timedelta(hours=1),pd.to_datetime(t,unit='ms',utc=True)),fillcolor=col,opacity=.13,line_width=0,layer='below')
    fig.update_layout(template='plotly_dark',paper_bgcolor='#1a1c1f',plot_bgcolor='#1a1c1f',height=300,margin=dict(l=12,r=12,t=12,b=12),showlegend=False,yaxis=dict(gridcolor='#383b40'),xaxis=dict(gridcolor='#282b30'))
    st.plotly_chart(fig,use_container_width=True)
    # Regime strip: missing intervals remain blank, not filled.
    tail=f.tail(2400);lo=int(tail.close_ms.iloc[0]);hi=max(lo+3600000,int(tail.close_ms.iloc[-1])+3600000);span=hi-lo;rects=[]
    for _,a in tail.groupby((tail.global_regime.ne(tail.global_regime.shift())|tail.close_ms.diff().ne(3600000)).cumsum()):
        col=COLORS.get(a.global_regime.iloc[0], '#45484e');x=1000*(int(a.close_ms.iloc[0])-lo)/span;w=1000*(int(a.close_ms.iloc[-1])+3600000-int(a.close_ms.iloc[0]))/span;rects.append(f'<rect x="{x:.2f}" y="0" width="{w:.2f}" height="10" fill="{col}"/>')
    st.markdown('<svg viewBox="0 0 1000 10" width="100%" height="10" preserveAspectRatio="none">'+''.join(rects)+'</svg><div class="mi-legend">🟢 Alcista · 🔴 Bajista · 🟡 Recuperación · ⚪ Mixto / N/D</div>',unsafe_allow_html=True)
else:st.info('El gráfico se completará con los snapshots del servicio.')
st.markdown('**Strategy Engine · investigación**')
r=cache['5m'];v=r.get('btc_return_24h');gate='N/D' if not finite(v) else 'Condición experimental cumplida' if v<=-3 else 'Condición no cumplida'
if mode=='LIVE' and (state.get('pilot') or not state or (int(time.time()*1000)-state.get('heartbeat_ms',0))>180):gate='N/D · contexto no operativo'
for name,tf,val,col in [('SHORT Volume Climax','5m',gate,AMBER),('LONG Structural Recovery','5m','Benchmark negativo',GRAY),('SHORT Fail Retest','1m / 3m','En estudio',GRAY),('RSI Exhaustion','1m / 3m','En estudio',GRAY)]:
    st.markdown(f'<div class="mi-line"><div><b>{esc(name)}</b><div class="mi-small">{esc(tf)}</div></div><span style="color:{col}">{esc(val)}</span></div>',unsafe_allow_html=True)
st.caption('Gate BTC 24h ≤ −3% de investigación; LIVE usa endpoints horarios, no el instante exacto de entrada de V1.4-A. Market Flow mide retorno/volumen, no agresión real ni CVD. No ejecuta órdenes.')
with st.expander('Data Quality · fuente y cobertura'):
    st.json(state)
    for tf,r in cache.items():st.write(tf,{k:r.get(k) for k in ('close_ms','observed_ms','coverage_pct','valid_symbols','configured_symbols','source_counts','pilot')})
