"""Compact directional radar; uses the existing snapshots and main inspector."""
import re
import pandas as pd
import streamlit as st
from engine.live.data.rsi_market_core import TF_MS, PERIODS
from engine.live.data.rsi_market_pump_watch_v1 import WINDOWS
from engine.live.data.rsi_market_pump_watch_v11 import directional_rows


def render_pump_watch(snaps, active, source, now, valid_snapshot, date, p02=None):
    with st.expander('Pump / Dump Watchlist · radar', expanded=True):
        a,b,c,d=st.columns(4)
        direction=a.radio('Dirección',['PUMP','DUMP'],horizontal=True,key='rsi_pw_direction')
        suffix=direction.lower()
        threshold=b.number_input(f'{direction.title()} mínimo (%)',min_value=0.1,value=10.0,step=0.5,key=f'rsi_pw_min_{suffix}')
        window=c.selectbox('Ventana (min)',WINDOWS,index=2,key='rsi_pw_window')
        period=d.selectbox('RSI multi-timeframe',PERIODS,index=0,key='rsi_pw_period')
        a,b,c,d=st.columns(4)
        max_age=a.number_input('Edad máx. (min; 0 = todos)',min_value=0,max_value=120,value=0,step=1,key='rsi_pw_max_age')
        max_corr=b.number_input('Corrección máx. (%; 0 = todas)',min_value=0.,value=0.,step=.5,key='rsi_pw_max_corr')
        extreme=c.checkbox('Exigir RSI6 extremo',value=False,key=f'rsi_pw_extreme_{suffix}')
        limit=d.number_input('RSI6 desde base ≥' if direction=='PUMP' else 'RSI6 desde base ≤',min_value=0.,max_value=100.,value=95. if direction=='PUMP' else 5.,step=1.,key=f'rsi_pw_limit_{suffix}')
        snap=snaps.get('1m')
        if '1m' not in active or not valid_snapshot(snap,'1m',source,now):
            st.info('Esperando snapshot 1m vigente.'); return None
        tfs=[tf for tf in TF_MS if tf in active]
        valid={tf:s for tf,s in snaps.items() if tf in active and valid_snapshot(s,tf,source,now)}
        rows,eligible=directional_rows(snap,valid,tfs,window,threshold,period,direction,limit if extreme else None,max_age,max_corr,p02)
        st.caption(f'Cierre {date(snap["close_ms"])} · {eligible}/{snap["expected"]} ventanas completas · {len(rows)} activos filtrados. Solo velas cerradas; no es variación 24h ni señal de entrada.')
        if not eligible:
            st.info('Sin ventanas completas o snapshot anterior a esta actualización.'); return None
        if not rows:
            st.info('Ningún activo cumple los filtros en este cierre.'); return None
        labels={'symbol':'Activo','peak_pct':f'{direction.title()} %','current_pct':'Desde base %','pullback_pct':'Corrección %','peak_age_min':'Edad (min)','extreme_rsi6':'RSI6 máx.' if direction=='PUMP' else 'RSI6 mín.','price':'Precio'}
        if direction=='PUMP': labels['p02_recent']='P02 reciente'
        rsi_cols=[f'RSI {tf}' for tf in tfs]
        df=pd.DataFrame(rows)[list(labels)+rsi_cols].rename(columns=labels)
        excol=labels['extreme_rsi6']
        for col in rsi_cols+[excol]: df[col]=pd.to_numeric(df[col],errors='coerce')
        def rsi_color(v,p=period):
            if pd.isna(v): return ''
            if v>= (85 if p==6 else 70): return 'background-color:#9c303f;color:white'
            if v<= (15 if p==6 else 30): return 'background-color:#13785d;color:white'
            return ''
        style=df.style.format({**{col:'{:.1f}' for col in rsi_cols+[excol]},labels['peak_pct']:'{:.2f}','Desde base %':'{:.2f}','Corrección %':'{:.2f}','Precio':'{:.8g}'},na_rep='—')
        def extreme_color(v):
            if pd.isna(v): return ''
            if direction=='PUMP' and v>=limit: return 'background-color:#9c303f;color:white'
            if direction=='DUMP' and v<=limit: return 'background-color:#13785d;color:white'
            return ''
        if hasattr(style,'map'):
            style=style.map(rsi_color,subset=rsi_cols).map(extreme_color,subset=[excol])
        else:
            style=style.applymap(rsi_color,subset=rsi_cols).applymap(extreme_color,subset=[excol])
        st.dataframe(style,use_container_width=True,hide_index=True,height=min(500,75+35*len(df)))
        opts=[r['symbol'] for r in rows]; key=f'rsi_pw_symbol_{suffix}'
        if st.session_state.get(key) not in opts: st.session_state[key]=opts[0]
        a,b,c=st.columns([2,1,2])
        symbol=a.selectbox('Inspeccionar activo',opts,key=key)
        with b:
            if re.fullmatch(r'[A-Z0-9]+',symbol): st.link_button('Binance Futures',f'https://www.binance.com/en/futures/{symbol}')
        with c:
            inspect=st.button('Cargar inspector 1m · RSI6',key='rsi_pw_inspect')
        st.caption('Corrección: desde pico (PUMP) o rebote desde valle (DUMP). RSI6 desde base: color si alcanza el umbral configurado, no necesariamente en el pico/valle. RSI de cada TF: último cierre vigente; — = desconocido.')
        if direction=='PUMP': st.caption('P02 reciente: edad de la última formación registrada en el snapshot (hasta 11m), no confirma que siga válida; No = sin formación reciente con cobertura completa; — = dato no disponible o bootstrap.')
        return symbol if inspect else None
