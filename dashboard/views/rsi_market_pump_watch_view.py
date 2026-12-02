"""Pump preselection in Live Monitor, using only the existing snapshot MGET."""
import pandas as pd
import streamlit as st
from engine.live.data.rsi_market_core import TF_MS, PERIODS
from engine.live.data.rsi_market_pump_watch_v1 import WINDOWS, watch_rows


def render_pump_watch(snaps, active, source, now, valid_snapshot, date):
    with st.expander('Pump Watchlist · preselección de activos', expanded=True):
        st.caption('Solo velas cerradas de 1m. Subida máxima desde un mínimo anterior a un máximo posterior dentro de la ventana. No es una señal P02 ni la variación de 24h.')
        a,b,c,d=st.columns(4)
        threshold=a.number_input('Pump mínimo (%)',min_value=0.1,value=10.0,step=0.5,key='rsi_pw_min')
        window=b.selectbox('Ventana (min)',WINDOWS,index=2,key='rsi_pw_window')
        period=c.selectbox('RSI multi-timeframe',PERIODS,index=0,key='rsi_pw_period')
        extreme=d.checkbox('Exigir RSI6 extremo',value=False,key='rsi_pw_extreme')
        min_rsi6=st.number_input('RSI6 máximo desde la base ≥',min_value=0.0,max_value=100.0,value=95.0,step=1.0,key='rsi_pw_extreme_min') if extreme else None
        snap=snaps.get('1m')
        if '1m' not in active or not valid_snapshot(snap,'1m',source,now):
            st.info('Esperando snapshot 1m vigente.'); return
        tfs=[tf for tf in TF_MS if tf in active]
        valid={tf:s for tf,s in snaps.items() if tf in active and valid_snapshot(s,tf,source,now)}
        rows,eligible=watch_rows(snap,valid,tfs,window,threshold,period,min_rsi6)
        st.caption(f'Cierre {date(snap["close_ms"])} · {eligible}/{snap["expected"]} activos con ventana completa · {len(rows)} cumplen filtros.')
        if not eligible:
            st.info('Sin ventanas completas o snapshot anterior a esta actualización.'); return
        if not rows:
            st.info('Ningún activo cumple los filtros en este cierre.'); return
        labels={'symbol':'Activo','peak_pct':'Pump máximo %','current_pct':'Desde base %','pullback_pct':'Retroceso desde pico %','peak_age_min':'Edad pico (min)','max_rsi6':'RSI6 máx. desde base','price':'Precio'}
        rsi_cols=[f'RSI {tf}' for tf in tfs]
        df=pd.DataFrame(rows)[list(labels)+rsi_cols].rename(columns=labels)
        for col in rsi_cols+['RSI6 máx. desde base']:
            df[col]=pd.to_numeric(df[col],errors='coerce')
        def rsi_color(v):
            if pd.isna(v): return ''
            if v>= (85 if period==6 else 70): return 'background-color:#9c303f;color:white'
            if v<= (15 if period==6 else 30): return 'background-color:#13785d;color:white'
            return ''
        style=df.style.format({**{col:'{:.1f}' for col in rsi_cols+['RSI6 máx. desde base']},'Pump máximo %':'{:.2f}','Desde base %':'{:.2f}','Retroceso desde pico %':'{:.2f}','Precio':'{:.8g}'},na_rep='—')
        style=style.map(rsi_color,subset=rsi_cols) if hasattr(style,'map') else style.applymap(rsi_color,subset=rsi_cols)
        st.dataframe(style,use_container_width=True,hide_index=True,height=min(500,75+35*len(df)))
        st.caption('RSI de cada TF = último cierre vigente, nunca posterior al cierre 1m; faltantes se muestran como —. RSI6 máximo desde base puede haber ocurrido antes o después del pico. El pump puede haber terminado: observá Desde base y Edad pico.')
        st.caption('Cierres RSI: ' + ' · '.join(f"{tf}: {date(valid[tf]['close_ms']) if tf in valid and valid[tf]['close_ms']<=snap['close_ms'] else '—'}" for tf in tfs))
