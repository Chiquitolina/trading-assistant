from datetime import date
import pandas as pd
import streamlit as st
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from services.store import Store
from services.metrics import HORIZONS

@st.cache_resource
def store():
    return Store()

def setup(title, subtitle):
    st.title(title)
    st.caption(subtitle)
    st.sidebar.markdown("### QUANT / Research")
    st.sidebar.caption("Market Behavior · noviembre 2026 · datos históricos")
    st.sidebar.caption(f"Motor: {store().engine.upper()} / Parquet")
    st.sidebar.info("Investigación descriptiva. Sin señales ni ejecución.")
    return store()

def universe(s):
    return st.sidebar.selectbox('Universo', ['COIN','Todos','EQUITY','HK_EQUITY','PREMARKET'],key='universe')

def select_day():
    return st.date_input('Jornada UTC',value=date(2026,11,1),min_value=date(2026,11,1),max_value=date(2026,11,30)).isoformat()

def horizon(default=15):
    return st.selectbox('Horizonte futuro (min)',HORIZONS,index=HORIZONS.index(default))

def table(d,name='tabla'):
    st.dataframe(d,hide_index=True,use_container_width=True)
    st.download_button('Exportar CSV',d.to_csv(index=False).encode('utf-8'),file_name=name+'.csv',mime='text/csv',key='download_'+name)

def chart(fig):
    fig.update_layout(template='plotly_dark',paper_bgcolor='#101722',plot_bgcolor='#101722',margin=dict(l=20,r=20,t=38,b=25),legend=dict(orientation='h'),font=dict(color='#dce6f3'))
    st.plotly_chart(fig,use_container_width=True)

def display_time(ms, tz):
    return pd.to_datetime(ms,unit='ms',utc=True).dt.tz_convert(tz).dt.strftime('%d/%m %H:%M')

def candles_chart(c, symbol, tz='America/Argentina/Buenos_Aires'):
    if c.empty:
        st.info('Sin barras completas disponibles en este instante.');return
    x=display_time(c.available_at,tz)
    fig=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.75,.25],vertical_spacing=.03)
    fig.add_trace(go.Candlestick(x=x,open=c.open,high=c.high,low=c.low,close=c.close,name=symbol,increasing_line_color='#3ed6b4',decreasing_line_color='#ef7387'),row=1,col=1)
    fig.add_trace(go.Bar(x=x,y=c.quote,name='Quote USDT',marker_color='#527eae'),row=2,col=1)
    fig.update_layout(height=510,xaxis_rangeslider_visible=False,title=f'{symbol} · cierre de barra 15m · {tz}')
    chart(fig)

def tz_picker():
    return st.sidebar.radio('Horario de gráficos',['America/Argentina/Buenos_Aires','UTC'],format_func=lambda x:'Argentina (UTC−3)' if x!='UTC' else 'UTC')

def metrics_row(r):
    a,b,c,d=st.columns(4)
    a.metric('Referencias',f'{int(r.n):,}')
    b.metric('Rango medio',f'{r.mean_range:.3f}%')
    c.metric('Eficiencia media',f'{r.mean_eff:.3f}')
    d.metric('Excursión ≥ 0,16%',f'{r["p_range_gt_0.16"]:.1%}')
