"""Pure chart builder. POST hidden by default in UI."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

def chart(b,t,row,show_post,pre,post):
    # UTC exclusive closes on all panels; visible boundary exactly at stage close.
    i=int(np.searchsorted(t,int(row.close_ms)));base=int(np.searchsorted(t,int(row.base_ms))) if 'base_ms' in row and pd.notna(row.base_ms) else i
    if i>=len(t) or t[i]!=row.close_ms:raise ValueError('signal not aligned')
    lo=max(0,min(base,i-pre+1));hi=min(len(t),i+1+(post if show_post else 0));v=b[lo:hi];x=pd.to_datetime(t[lo:hi],unit='ms',utc=True)
    fig=make_subplots(rows=3,cols=1,shared_xaxes=True,row_heights=[.61,.16,.23],vertical_spacing=.035)
    fig.add_trace(go.Candlestick(x=x,open=v[:,0],high=v[:,1],low=v[:,2],close=v[:,3],name='Precio'),row=1,col=1)
    fig.add_trace(go.Bar(x=x,y=v[:,5],name='Volumen cotizado'),row=2,col=1)
    fig.add_trace(go.Scatter(x=x,y=v[:,6],name='RSI6'),row=3,col=1)
    for key,label in [('base_ms','Base'),('anchor_ms','H1/L1'),('h2_ms','H2/L2')]:
        if key not in row or pd.isna(row[key]):continue
        j=int(np.searchsorted(t,int(row[key])))
        if lo<=j<hi and t[j]==row[key]:
            y=b[j,2 if (key=='base_ms')==(row.direction=='SHORT') else 1]
            fig.add_trace(go.Scatter(x=[pd.to_datetime(t[j],unit='ms',utc=True)],y=[y],mode='markers+text',text=[label],textposition='top center',name=label),row=1,col=1)
    for y in (5,15,50,85,95):fig.add_hline(y=y,line_dash='dot',opacity=.4,row=3,col=1)
    fig.add_vline(x=pd.to_datetime(int(row.close_ms),unit='ms',utc=True).to_pydatetime(),line_dash='dash',line_color='orange')
    fig.update_layout(height=780,xaxis_rangeslider_visible=False,showlegend=False);fig.update_yaxes(range=[0,100],row=3,col=1)
    return fig

