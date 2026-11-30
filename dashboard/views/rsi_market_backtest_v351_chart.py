"""Pure Plotly OHLC inspector for V3.5.1."""
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data.rsi_market_history_v351 import STEP

def inspector(grid,origin,trade,pre=40,post=30,show_post=True):
    signal=(int(trade['signal_close_ms'])-origin)//STEP-1
    entry=(int(trade['entry_open_ms'])-origin)//STEP
    end=(int(trade['exit_bar_open_ms'])-origin)//STEP
    a=max(0,signal-pre);b=min(len(grid),max(end,entry)+post+1 if show_post else signal+1)
    x=pd.to_datetime([origin+i*STEP for i in range(a,b)],unit='ms',utc=True);g=grid[a:b]
    fig=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.67,.33],vertical_spacing=.05)
    fig.add_trace(go.Candlestick(x=x,open=g[:,0],high=g[:,1],low=g[:,2],close=g[:,3],name='OHLC 1m'),row=1,col=1)
    fig.add_trace(go.Scatter(x=x,y=g[:,6],name='RSI 6',connectgaps=False,line=dict(color='#a58adb')),row=2,col=1)
    threshold=float(trade['threshold']);fig.add_hline(y=threshold,row=2,col=1,line_dash='dash',line_color='#eab308');fig.update_yaxes(range=[0,100],row=2,col=1)
    fig.add_vline(x=pd.to_datetime(int(trade['signal_close_ms']),unit='ms',utc=True),line_color='#eab308',line_dash='dash')
    if show_post:
        sign=1 if trade['side']=='LONG' else -1;p=float(trade['entry_price']);
        for price,color in ((p,'#899ab3'),(p*(1+sign*float(trade['tp'])/100),'#16a878'),(p*(1-sign*float(trade['sl'])/100),'#ef5267')):
            fig.add_shape(type='line',x0=pd.to_datetime(int(trade['entry_open_ms']),unit='ms',utc=True),x1=pd.to_datetime(int(trade['exit_known_ms']),unit='ms',utc=True),y0=price,y1=price,line=dict(color=color,dash='dot'),row=1,col=1)
        fig.add_trace(go.Scatter(x=pd.to_datetime([int(trade['entry_open_ms']),int(trade['exit_bar_open_ms'])],unit='ms',utc=True),y=[trade['entry_price'],trade['exit_price']],mode='markers',name='Entrada / vela de salida',marker=dict(size=10,symbol=['triangle-up','x'])),row=1,col=1)
    fig.update_layout(template='plotly_dark',height=690,xaxis_rangeslider_visible=False,margin=dict(l=15,r=15,t=25,b=20));return fig


