"""Read-only independent Streamlit entrypoint. Never writes Redis or sends orders."""
import argparse,json
from pathlib import Path
import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from engine.live.data.market_intelligence_v1 import TF, asof_snapshot

p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--redis-host',default='127.0.0.1');p.add_argument('--redis-port',type=int,default=6379);p.add_argument('--redis-db',type=int,default=0);args=p.parse_args()
st.set_page_config(page_title='Quant System · Market Intelligence',layout='wide')
st.title('QUANT SYSTEM');st.caption('Market Intelligence & Strategy Engine · V1.4-B / research only')
root=Path(args.run)
@st.cache_data
def read(tf,stamp):
    d=pd.read_csv(root/f'{tf}.csv.gz');return d.set_index('close_ms')

def fmt(x, suffix='%'):
    return 'N/D' if x is None or pd.isna(x) else f'{x:+.2f}{suffix}'

def value(x,suffix='%'):
    return 'N/D' if x is None or pd.isna(x) else f'{x:.2f}{suffix}'

def cards(b,r,f):
    a,c,d=st.columns(3)
    with a:
        with st.container(border=True):
            st.subheader('BTC REGIME');st.metric('Retorno de la vela',fmt(b.get('return_pct')))
            st.metric('Retorno móvil 24h',fmt(b.get('btc_return_24h')))
            st.caption(' · '.join(k+': '+fmt(b.get('btc_return_'+k)) for k in ['1h','4h','7d']))
    with c:
        with st.container(border=True):
            st.subheader('MARKET BREADTH');st.metric('Símbolos positivos',value(r.get('breadth')))
            st.caption(f"Cobertura: {r.get('valid_symbols','N/D')} / {r.get('configured_symbols','N/D')}")
            if pd.notna(r.get('breadth')): st.progress(max(0.,min(1.,float(r['breadth'])/100)))
            st.caption('Delta: '+fmt(r.get('breadth_delta_pp'),' pp')+' · excl. BTC: '+value(r.get('breadth_ex_btc')))
    with d:
        with st.container(border=True):
            st.subheader('MARKET FLOW');st.metric('Volumen relativo mediano',value(f.get('median_relative_volume'),'×'))
            st.metric('Debilidad de volumen (ranking original)',value(f.get('high_volume_weakness_pct')))
            st.caption('Negativos con volumen ≥1,5×: '+value(f.get('negative_high_volume_pct')))

mode=st.radio('Modo',['HISTORICAL','LIVE · Redis lectura'],horizontal=True)
cs=st.columns(3); bt=cs[0].selectbox('BTC Regime',list(TF),index=4); br=cs[1].selectbox('Market Breadth',list(TF),index=3); fl=cs[2].selectbox('Market Flow',list(TF),index=3)
if mode.startswith('LIVE'):
    try:
        from dashboard.services.market_flow_dashboard_service import MarketFlowDashboardService
        svc=MarketFlowDashboardService(host=args.redis_host,port=args.redis_port,db=args.redis_db)
        def live(tf):
            if tf not in ('1h','4h'): return {}
            snap=svc.get_snapshot(tf,min_coverage_pct=95)
            if not snap: st.warning(f'{tf}: {svc.last_error}');return {}
            import time
            if int(snap.get('calculated_at',0))>int(time.time()*1000) or snap['market_flow_close_timestamp']>int(time.time()*1000): return {}
            table=svc.build_symbol_table(snap); ret='return_pct_'+tf; vol='relative_volume_'+tf
            b=table[table.symbol=='BTCUSDT'] if not table.empty else table
            return {'return_pct':None if b.empty else b.iloc[0][ret],'breadth':snap['market_breadth_'+tf],'valid_symbols':snap['valid_universe_size'],'configured_symbols':snap['configured_universe_size'],'median_relative_volume':None if table.empty else table[vol].median(),'high_volume_weakness_pct':None if table.empty else 100*(table.flow_group=='High-volume weakness').mean(),'negative_high_volume_pct':None if table.empty else 100*((table[ret]<0)&(table[vol]>=1.5)).mean(),'close_ms':snap['market_flow_close_timestamp']}
        cache={tf:live(tf) for tf in set([bt,br,fl])};cards(cache[bt],cache[br],cache[fl]);st.caption('LIVE usa únicamente snapshots originales 1h/4h, sin persistir ni reconstruir series. Refrescá la página para releer.')
        for name,tf in [('BTC',bt),('Breadth',br),('Flow',fl)]:
            if cache[tf]: st.caption(name+' cierre UTC: '+str(pd.to_datetime(cache[tf]['close_ms'],unit='ms',utc=True)))
        st.info('Global Regime y habilitación LIVE no implementados: faltan retornos móviles sincronizados y validación.')
    except Exception as e: st.error(f'LIVE no disponible: {e}')
    st.stop()
if not (root/'manifest.json').exists(): st.error('Ejecutá el constructor histórico primero.');st.stop()
meta=json.loads((root/'manifest.json').read_text()); frames={tf:read(tf,(root/f'{tf}.csv.gz').stat().st_mtime_ns) for tf in set([bt,br,fl,'1h','5m'])}
lo=pd.to_datetime(meta['btc_start_ms'],unit='ms',utc=True).date();hi=pd.to_datetime(meta['btc_end_ms']-1,unit='ms',utc=True).date()
x,y=st.columns(2);date=x.date_input('Fecha UTC',hi,min_value=lo,max_value=hi);clock=y.time_input('Hora UTC',pd.Timestamp('23:55').time());t=int(pd.Timestamp.combine(date,clock).tz_localize('UTC').timestamp()*1000)
rows={tf:asof_snapshot(frames[tf],t,tf) or {} for tf in set([bt,br,fl,'1h','5m'])}
cards(rows[bt],rows[br],rows[fl]);st.caption('Todas las métricas se leen al último cierre completo de su propia temporalidad. Sin forward fill.');
for name,tf in [('BTC',bt),('Breadth',br),('Flow',fl)]:
    step=TF[tf]*60000; origin=345600000 if tf=='7D' else 0; bound=(t-origin)//step*step+origin
    st.caption(name+' cierre UTC: '+(str(pd.to_datetime(bound,unit='ms',utc=True)) if rows[tf] else 'N/D'))
g=rows['1h'];st.subheader('GLOBAL MARKET REGIME · 1h');st.write(g.get('global_regime','UNKNOWN'));st.caption('Clasificación descriptiva experimental; la regla global exige contexto colectivo suficiente.')
f=frames['1h'].loc[:t].copy();f.index=pd.to_datetime(f.index,unit='ms',utc=True)
fig=go.Figure(go.Scatter(x=f.index,y=f.btc_price,name='BTCUSDT',line=dict(color='#d7e4ef')))
# Shade contiguous hourly regimes; unknown remains neutral.
colors={'BEARISH EXPANSION':'rgba(220,70,70,.17)','BULLISH EXPANSION':'rgba(35,180,140,.17)','BEARISH RECOVERY':'rgba(220,170,65,.17)','MIXED / TRANSITION':'rgba(130,130,130,.13)'}
if len(f):
    groups=f.global_regime.ne(f.global_regime.shift()).cumsum()
    for _,g1 in f.groupby(groups):
        color=colors.get(g1.global_regime.iloc[0]);
        if color: fig.add_vrect(x0=g1.index[0],x1=min(g1.index[-1]+pd.Timedelta(hours=1),pd.to_datetime(t,unit='ms',utc=True)),fillcolor=color,layer='below',line_width=0)
fig.update_layout(template='plotly_dark',height=380,margin=dict(l=10,r=10,t=20,b=10));st.plotly_chart(fig,use_container_width=True)
for tf,col,title in [(br,'breadth','Market Breadth'),(fl,'median_relative_volume','Market Flow')]:
    q=frames[tf].loc[:t,col].dropna() if col in frames[tf] else pd.Series(dtype=float)
    if len(q): q.index=pd.to_datetime(q.index,unit='ms',utc=True);st.line_chart(q)
    else: st.caption(title+': sin cobertura válida para el histórico seleccionado.')
st.subheader('Strategy Engine');st.dataframe(pd.DataFrame([{'Estrategia':'SHORT Volume Climax','Estado investigación':rows['5m'].get('short_climax_gate','UNKNOWN'),'Regla':'BTC 24h ≤ −3%; filtro V1.4-A exploratorio'},{'Estrategia':'LONG Structural Recovery','Estado investigación':'BENCHMARK NEGATIVO','Regla':'Sin habilitación'},{'Estrategia':'SHORT Fail Retest','Estado investigación':'EN ESTUDIO','Regla':'Sin habilitación'},{'Estrategia':'RSI Exhaustion','Estado investigación':'EN ESTUDIO','Regla':'Sin habilitación'}]),hide_index=True,use_container_width=True)
st.caption('No autoriza órdenes. Universo fijo de investigación; no se ha resuelto sesgo de supervivencia. El gate mostrado usa el snapshot de 5m y no sustituye el cálculo exacto al instante de la señal.')
with st.expander('Data Quality'):st.json(meta)
