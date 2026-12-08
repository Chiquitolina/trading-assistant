"""Extend V1.3 price/volume/RSI with synchronized PRE-safe CVD and delta."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data.quant_features_orderflow_v14 import cvd_ohlc
from dashboard.views.quant_features_volume_v13_chart import chart as volume_chart

def chart(b,t,row,flow,show=False,pre=80,post=30,relative=True):
    parent,audit=volume_chart(b,t,row,show,pre,post,relative)
    x=pd.DatetimeIndex(pd.to_datetime(parent.data[0].x,utc=True));ms=x.as_unit('ms').asi8 if hasattr(x,'as_unit') else x.asi8//1000000
    # Calculate only up to visible endpoint. Earlier covered history defines CVD origin.
    source=flow[flow.close_ms.le(int(ms[-1]))].copy();cvd=cvd_ohlc(source);source=source.join(cvd).set_index('close_ms');v=source.reindex(ms)
    fig=make_subplots(rows=5,cols=1,shared_xaxes=True,row_heights=[.41,.12,.15,.2,.12],vertical_spacing=.025)
    for tr in parent.data:
        idx=int((tr.yaxis or 'y').replace('y','') or '1');fig.add_trace(tr,row=idx,col=1)
    # Do not draw the parent detection line twice; transfer original shapes except full-height lines.
    for sh in parent.layout.shapes:
        if sh.yref=='paper' or (sh.yref and 'domain' in sh.yref and sh.type=='line' and sh.x0==sh.x1):continue
        fig.add_shape(sh)
    fig.add_trace(go.Candlestick(x=x,open=v.open,high=v.high,low=v.low,close=v.close,name='CVD OHLC (USDT)',increasing_line_color='#54b98c',decreasing_line_color='#d77575'),row=4,col=1)
    fig.add_trace(go.Bar(x=x,y=v.delta_pct,marker_color=np.where(v.delta_pct>=0,'#54b98c','#d77575'),name='Delta agresor %'),row=5,col=1)
    # Optional POC markers on the main price panel, only covered bars.
    fig.add_trace(go.Scatter(x=x,y=v.poc_price,mode='markers',marker=dict(color='#c8a66a',size=4),name='POC por vela',visible='legendonly'),row=1,col=1)
    fig.add_vline(x=pd.to_datetime(int(row.close_ms),unit='ms',utc=True).to_pydatetime(),line_dash='dash',line_color='orange')
    fig.add_hline(y=0,row=5,col=1,opacity=.4);fig.update_yaxes(range=[0,100],row=3,col=1);fig.update_yaxes(title_text='CVD USDT',row=4,col=1);fig.update_yaxes(title_text='Delta %',range=[-100,100],row=5,col=1)
    fig.update_yaxes(title_text=parent.layout.yaxis2.title.text,row=2,col=1);fig.update_layout(height=1080,showlegend=True,legend=dict(orientation='h'),hovermode='x unified');fig.update_xaxes(rangeslider_visible=False)
    # Gaps are NaN; no artificial candles. POC and CVD share close timestamps.
    return fig,audit,v.reset_index().rename(columns={'index':'close_ms'})
