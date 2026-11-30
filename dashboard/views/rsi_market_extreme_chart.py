"""Price/RSI archived close inspector; independent of Streamlit."""
from datetime import datetime, timezone
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data.rsi_market_extreme import inspector

def dt(ms): return datetime.fromtimestamp(ms/1000,timezone.utc)

def chart(data,event,pre,post,low,high):
    f=pd.DataFrame(inspector(data,event,pre,post)); f['close_utc']=pd.to_datetime(f.close_ms,unit='ms',utc=True); fig=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.64,.36],vertical_spacing=.06)
    x=f.close_utc
    fig.add_trace(go.Scatter(x=x,y=f.price,name='Precio de cierre',line=dict(color='#25bcb8'),connectgaps=False),row=1,col=1)
    fig.add_trace(go.Scatter(x=x,y=f.rsi,name=f'RSI {data.period}',line=dict(color='#ab8af5'),connectgaps=False),row=2,col=1)
    for y in (low,50,high): fig.add_hline(y=y,line_dash='dot',row=2,col=1)
    fig.add_hrect(y0=high,y1=100,fillcolor='#ef5267',opacity=.12,line_width=0,row=2,col=1)
    fig.add_hrect(y0=0,y1=low,fillcolor='#16a878',opacity=.12,line_width=0,row=2,col=1)
    t=dt(event['close_ms']); color='#16a878' if event['side']=='LONG' else '#ef5267'
    for row,y in [(1,event['price']),(2,event['rsi'])]:
        fig.add_vline(x=t,line_dash='dash',line_color='#eab308',row=row,col=1)
        fig.add_trace(go.Scatter(x=[t],y=[y],name='Extremo inicial',mode='markers',marker=dict(size=9,color=color),showlegend=row==1),row=row,col=1)
    fig.update_yaxes(range=[0,100],row=2,col=1)
    fig.update_layout(height=520,template='plotly_dark',margin=dict(l=10,r=15,t=20,b=15),hovermode='x unified',legend=dict(orientation='h'))
    return fig

