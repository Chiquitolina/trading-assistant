"""Geometry inspection on actual dataset candles, with no POST leakage."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


def anchors(b,t,row):
    keys=('base_ms','anchor_ms','valley_ms','h2_ms'); ix=[]
    for k in keys:
        ms=int(row[k]);i=int(np.searchsorted(t,ms))
        if i>=len(t) or t[i]!=ms:raise ValueError('Unaligned anchor '+k)
        ix.append(i)
    base,h1,valley,h2=ix
    if not base<h1<valley<h2 or t[h2]>row.close_ms:raise ValueError('Invalid anchor order')
    short=row.direction=='SHORT'; extreme=1 if short else 2; opposite=2 if short else 1
    prices=np.array([b[base,opposite],b[h1,extreme],b[valley,opposite],b[h2,extreme]])
    stored=[row[k] for k in ('base_price','h1_price','valley_price','h2_price')]
    if not np.isfinite(prices).all() or not np.allclose(prices,stored,rtol=1e-8,atol=1e-12):raise ValueError('Source candles differ from stored geometry')
    signed=(1 if short else -1)*b[:,extreme]
    prior=signed[base+1:h1+1];mid=signed[h1+1:h2]
    if not np.isfinite(prior).all() or not np.isfinite(mid).all():raise ValueError('Missing candle in geometry')
    audit=dict(h1_is_pre_impulse_extreme=bool(signed[h1]>=prior.max()),h1_is_local_price_pivot=bool(signed[h1]>=signed[h1-1] and signed[h1]>=signed[h1+1]),intermediate_exceeds_h1=bool(mid.max()>signed[h1]),h1_gap_to_pre_extreme_pct=float(100*(prior.max()-signed[h1])/prices[1]))
    return ix,prices,audit


def chart(b,t,row,show_post=False,pre=80,post=30):
    ix,prices,audit=anchors(b,t,row);base,h1,valley,h2=ix
    i=int(np.searchsorted(t,int(row.close_ms)))
    if i>=len(t) or t[i]!=row.close_ms:raise ValueError('Stage not aligned')
    lo=max(0,min(base,i-pre+1));hi=min(len(t),i+1+(post if show_post else 0));x=pd.to_datetime(t[lo:hi],unit='ms',utc=True);v=b[lo:hi]
    fig=make_subplots(rows=3,cols=1,shared_xaxes=True,row_heights=[.61,.16,.23],vertical_spacing=.035)
    fig.add_trace(go.Candlestick(x=x,open=v[:,0],high=v[:,1],low=v[:,2],close=v[:,3],name='Precio'),row=1,col=1)
    fig.add_trace(go.Bar(x=x,y=v[:,5],name='Volumen cotizado'),row=2,col=1)
    fig.add_trace(go.Scatter(x=x,y=v[:,6],name='RSI6'),row=3,col=1)
    labels=['Base','H1','Valle','H2'] if row.direction=='SHORT' else ['Base','L1','Rebote','L2']
    ax=pd.to_datetime(t[ix],unit='ms',utc=True)
    fig.add_trace(go.Scatter(x=ax,y=prices,mode='lines+markers+text',text=labels,textposition=['bottom center','top center','bottom center','top center'] if row.direction=='SHORT' else ['top center','bottom center','top center','bottom center'],line=dict(color='#e5ae59',dash='dot',width=2),marker=dict(size=9),name='Geometría PRE'),row=1,col=1)
    fig.add_trace(go.Scatter(x=ax[[1,3]],y=prices[[1,3]],mode='lines',line=dict(color='#e66a6a',dash='dash'),name='Extensión precio'),row=1,col=1)
    fig.add_trace(go.Scatter(x=ax[[1,3]],y=b[[h1,h2],6],mode='lines+markers',line=dict(color='#e66a6a',dash='dash'),name='Divergencia RSI'),row=3,col=1)
    for y in (5,15,50,85,95):fig.add_hline(y=y,line_dash='dot',opacity=.3,row=3,col=1)
    fig.add_vline(x=pd.to_datetime(int(row.close_ms),unit='ms',utc=True).to_pydatetime(),line_dash='dash',line_color='orange')
    fig.update_layout(height=780,xaxis_rangeslider_visible=False,showlegend=False);fig.update_yaxes(range=[0,100],row=3,col=1)
    return fig,audit
