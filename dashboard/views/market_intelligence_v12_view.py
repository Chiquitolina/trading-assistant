"""Quant System dark overview; read-only historical files and LIVE SQLite."""
import argparse, html, json, math, sqlite3, time
from pathlib import Path
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from engine.live.data.market_intelligence_v1 import TF, MIN
from engine.live.data.market_intelligence_v12 import Context, frame_context, global_context, breadth, num, UNKNOWN, COLORS as REG_COLORS
from plotly.subplots import make_subplots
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


@st.cache_data(show_spinner=False)
def historical(path,stamp):return Context.historical(path)

def with_series(ctx,tf,t):
    r=dict(ctx.at(tf,t));c=r.get('close_ms')
    if not r or ctx.observed:return r
    step=TF[tf]*MIN;r['series']=[dict(ctx.frames[tf].get(x,{}),close_ms=x) for x in range(c-23*step,c+1,step)]
    return r

def display_matrix(rows):
    st.markdown('### Contexto multitemporal')
    headers=['TF','BTC','Breadth','Δ Breadth','Vol. relativo','Retorno mediano','Régimen TF','Cobertura','Cierre UTC']
    table='<table style="width:100%;border-collapse:collapse;font-size:13px"><thead><tr>'+''.join(f'<th style="text-align:left;padding:8px;color:#a4a9b0">{esc(h)}</th>' for h in headers)+'</tr></thead><tbody>'
    for tf,r in rows.items():
        f=frame_context(r);v=f['breadth'];bar='' if v is None else f'<div style="height:4px;background:#45484e;border-radius:3px;width:100%;margin-top:5px"><div style="height:4px;width:{max(0,min(100,v))}%;background:{GREEN if v>=50 else RED};border-radius:3px"></div></div>'
        vals=[esc(tf),f'<span style="color:{color(f["btc"])}">{fmt(f["btc"],signed=True)}</span>',fmt(v)+(' *' if f['breadth_kind']=='Direccional' else '')+bar,fmt(f['delta'],' pp',True),fmt(f['volume'],'×'),fmt(f['median_return'],signed=True),f'<span style="color:{REG_COLORS[f["state"]]}">{esc(f["state"])}</span>',fmt(f['coverage']),esc(utc(r.get('close_ms')))];table+='<tr>'+''.join(f'<td style="padding:10px 8px;border-top:1px solid #34373b">{x}</td>' for x in vals)+'</tr>'
    st.markdown(table+'</tbody></table>',unsafe_allow_html=True)
    st.caption('* Breadth direccional: no exige 42 velas de volumen. Régimen TF exige Breadth Flow y cobertura ≥95%.')

def plot_timeline(f,tf):
    if f.empty:st.info('Sin snapshots en este intervalo.');return
    x=pd.to_datetime(f.time_ms,unit='ms',utc=True)
    fig=make_subplots(rows=4,cols=1,shared_xaxes=True,vertical_spacing=.055,row_heights=[.38,.24,.24,.14],subplot_titles=('BTCUSDT · precio al cierre disponible','Market Breadth · universo Flow','Market Flow · volumen relativo y retorno mediano','Régimen global · muestras causales'))
    def vec(k):return pd.to_numeric(f[k],errors='coerce')
    fig.add_trace(go.Scatter(x=x,y=vec('btc_price'),name='BTC',line=dict(color=WHITE,width=2),connectgaps=False),row=1,col=1)
    fig.add_trace(go.Scatter(x=x,y=vec('breadth'),name='Breadth %',line=dict(color=GREEN,width=2),connectgaps=False),row=2,col=1);fig.add_hline(y=50,line_dash='dot',line_color=GRAY,row=2,col=1);fig.update_yaxes(range=[0,100],row=2,col=1)
    colors=[GRAY if num(v) is None or v==0 else GREEN if v>0 else RED for v in vec('median_return')]
    fig.add_trace(go.Bar(x=x,y=vec('volume'),name='Volumen relativo',marker_color=colors,customdata=vec('median_return'),hovertemplate='%{x}<br>RV %{y:.2f}×<br>Retorno mediano %{customdata:.2f}%<extra></extra>'),row=3,col=1);fig.add_hline(y=1,line_dash='dot',line_color=GRAY,row=3,col=1)
    fig.add_trace(go.Scatter(x=x,y=[1]*len(f),mode='markers',marker=dict(symbol='square',size=8,color=[REG_COLORS.get(v,GRAY) for v in f.state]),text=f.state,hovertemplate='%{x}<br>%{text}<extra></extra>',name='Régimen'),row=4,col=1);fig.update_yaxes(visible=False,range=[0,2],row=4,col=1)
    fig.update_layout(template='plotly_dark',paper_bgcolor='#1a1c1f',plot_bgcolor='#1a1c1f',height=700,margin=dict(l=10,r=15,t=35,b=15),showlegend=False,hovermode='x unified');fig.update_xaxes(gridcolor='#282b30');fig.update_yaxes(gridcolor='#383b40')
    st.plotly_chart(fig,use_container_width=True,key='mi12_chart');st.caption(f'Gráficos de {tf} con eje UTC común. Barras RV coloreadas por signo del retorno mediano, no por agresión real. Los huecos no se rellenan.')

def page():
    st.markdown('<div class="mi-head">QUANT SYSTEM</div><div class="mi-sub">Universal Market Intelligence V1.2 · Multi-Timeframe & Regime Transition · research only</div>',unsafe_allow_html=True)
    mode=st.radio('Modo',['LIVE','HISTORICAL'],horizontal=True)
    cs=st.columns(3);bt=cs[0].selectbox('BTC Regime',list(TF),index=3);br=cs[1].selectbox('Market Breadth',list(TF),index=2);fl=cs[2].selectbox('Market Flow',list(TF),index=4)
    p1,p2=st.columns(2);tf=p1.selectbox('Temporalidad de gráficos', ['5m','15m','30m','1h','4h','1D','7D'],index=3);days=p2.selectbox('Ventana histórica (días)',[1,3,7,15,30,60,102],index=0 if mode=='LIVE' else 4)
    state={};now=int(time.time()*1000)
    if mode=='LIVE':
        t=now;start=t-days*86400000
        try:ctx=Context.live(args.live_db,start,t)
        except (sqlite3.Error,OSError,ValueError) as e:st.error('Lectura LIVE: '+str(e));return
        state=ctx.status;age=(now-state.get('heartbeat_ms',0))/1000
        st.caption(f"Servicio: {state.get('state','N/D')} · universo {state.get('universe','N/D')} · heartbeat {'N/D' if not state else f'{age:.0f}s'} · consulta {utc(t)}")
        if not state or age>180 or state.get('pilot'):st.warning('Contexto LIVE no operativo o desactualizado. Los estados mostrados son únicamente descriptivos.')
        st.caption('Histórico LIVE: únicamente snapshots realmente observados antes del instante consultado. Los mini gráficos pueden provenir de velas reconstruidas por V1.1.')
    else:
        root=Path(args.run);mp=root/'manifest.json'
        if not mp.is_file():st.error('Falta manifest.json en '+str(root));return
        meta=json.loads(mp.read_text());lo=pd.to_datetime(meta['btc_start_ms'],unit='ms',utc=True).date();hi=pd.to_datetime(meta['btc_end_ms']-1,unit='ms',utc=True).date()
        a,b=st.columns(2);date=a.date_input('Fecha UTC',hi,min_value=lo,max_value=hi);clock=b.time_input('Hora UTC',pd.Timestamp('23:55').time());t=int(pd.Timestamp.combine(date,clock).tz_localize('UTC').timestamp()*1000);start=t-days*86400000
        stamp=tuple((str(q),q.stat().st_mtime_ns) for q in sorted(root.glob('*.csv.gz')));ctx=historical(str(root),stamp)
        st.caption('Histórico reconstruido a cierre de vela; universo fijo actual. No equivale a observaciones LIVE ni resuelve sesgo de supervivencia.')
    st.button('Actualizar snapshots');rows=ctx.rows(t);cols=st.columns(3)
    for c,h in zip(cols,[card_btc(with_series(ctx,bt,t),bt),card_breadth(with_series(ctx,br,t),br),card_flow(with_series(ctx,fl,t),fl)]):c.markdown(h,unsafe_allow_html=True)
    g=global_context(rows);reg=g['state'];f=ctx.timeline(start,t,tf)
    # Sampled run length, not evidence of uninterrupted state between samples.
    dur=None
    if len(f) and reg!=UNKNOWN and f.iloc[-1].state==reg:
        d=num(f.iloc[-1].persistence_min);dur=d if d is not None else None
    st.markdown(f'<div class="mi-card mi-global"><div class="mi-label">GLOBAL MARKET REGIME · 1h / 4h / 1D</div><div class="mi-status" style="color:{REG_COLORS[reg]};font-size:21px">{esc(reg)}</div><div class="mi-sub">Alineación {fmt(g["alignment"],"",True)} / 100 · Intensidad Breadth {fmt(g["intensity"],"")} / 100 · TF válidas {g["valid_frames"]}/7 · Divergencia {"Sí" if g["divergence"] else "No" if g["divergence"] is False else "N/D"} · Persistencia muestreada {fmt(dur," min",digits=0)}</div><div class="mi-small">Umbrales experimentales, sin calibración ni permiso de trading. Persistencia limitada a la ventana y frecuencia de muestreo.</div></div>',unsafe_allow_html=True)
    display_matrix(rows);st.markdown('### Evolución sincronizada del mercado');plot_timeline(f,tf)
    st.markdown('### Transiciones detectadas')
    trans=f[f.transition.notna()] if len(f) else f
    if len(trans):
        tr=trans[['time_ms','transition','alignment','intensity']].tail(30).copy();tr['UTC']=tr.time_ms.map(utc);st.dataframe(tr[['UTC','transition','alignment','intensity']],use_container_width=True,hide_index=True)
    else:st.caption('Sin transición observable entre muestras válidas. Un hueco N/D reinicia la persistencia.')
    st.markdown('### Strategy Engine · investigación')
    for name,typ in [('SHORT Volume Climax','Benchmark congelado · filtro BTC en investigación'),('LONG Structural Recovery','Benchmark negativo'),('SHORT Fail Retest','En estudio'),('RSI Exhaustion','En estudio')]:st.markdown(f'<div class="mi-line"><b>{esc(name)}</b><span class="mi-small">{esc(typ)}</span></div>',unsafe_allow_html=True)
    with st.expander('Data Quality · cobertura, fuentes y frescura',expanded=False):
        st.json(state);audit=[]
        for tf,r in rows.items():
            f0=frame_context(r);audit.append({'TF':tf,'Cierre esperado':utc(boundary(t-ctx.settle,tf)),'Cierre obtenido':utc(r.get('close_ms')),'Observado UTC':utc(r.get('observed_ms')),'Flow %':f0['coverage'],'Direccional %':r.get('directional_coverage_pct'),'Símbolos válidos':r.get('valid_symbols'),'Fuentes':str(r.get('source_counts','reconstruido' if mode=='HISTORICAL' else 'N/D')),'RV N/D':f0['volume'] is None,'BTC N/D':f0['btc'] is None})
        st.dataframe(pd.DataFrame(audit),use_container_width=True,hide_index=True)
        st.caption('El warning All-NaN del productor V1.1 requiere revisar ventanas de volumen por símbolo. Este visor no altera sus cálculos ni oculta valores faltantes.')

if hasattr(st,'fragment'):
    st.caption('Actualización automática cada 30 segundos (módulo LIVE de solo lectura).')
    st.fragment(run_every=30)(page)()
else:
    st.info('Esta versión de Streamlit no dispone de fragment: actualización manual con el botón.');page()
