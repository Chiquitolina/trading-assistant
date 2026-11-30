"""Plotly inspector, pure function independent of Streamlit."""
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data.rsi_market_core import TF_MS
from engine.live.data.rsi_market_structures import band

def chart(e,post=(),transitions=(),show_post=False,extend=True,show_transitions=True,horizon=120):
    step=TF_MS[e['tf']]; confirm=e['confirmed_ms']; end=confirm+horizon*step
    rows=e['pre']+([b for b in post if b['timestamp']+step<=end] if show_post else [])
    # Separate segments for missing closes, including explicit None rather than bridging.
    by={b['timestamp']+step:b for b in rows}; times=list(range(min(by),max(by)+step,step)); dates=pd.to_datetime(times,unit='ms',utc=True)
    fig=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.60,.40],vertical_spacing=.06)
    fig.add_trace(go.Candlestick(x=dates,open=[by.get(t,{}).get('open') for t in times],high=[by.get(t,{}).get('high') for t in times],low=[by.get(t,{}).get('low') for t in times],close=[by.get(t,{}).get('close') for t in times],name='Precio'),row=1,col=1)
    fig.add_trace(go.Scatter(x=dates,y=[by.get(t,{}).get('rsi') for t in times],name='RSI',connectgaps=False,line=dict(color='#aa8df1')),row=2,col=1)
    for bound in e['bounds']:
        start=max(min(times),bound['origin_ms']); stop=max(times) if extend else confirm
        ts=[t for t in range(start,stop+step,step) if 0<=sum(band(bound,t,step))/2<=100]
        if not ts: continue
        xy=pd.to_datetime(ts,unit='ms',utc=True); ranges=[band(bound,t,step) for t in ts]; color='#ef5267' if bound['side']=='UPPER' else '#16c784'
        fig.add_trace(go.Scatter(x=xy,y=[a[0] for a in ranges],line=dict(color=color,dash='dot'),name=bound['side'],legendgroup=bound['side']),row=2,col=1)
        fig.add_trace(go.Scatter(x=xy,y=[a[1] for a in ranges],line=dict(color=color,dash='dot'),fill='tonexty',fillcolor='rgba(239,82,103,.12)' if bound['side']=='UPPER' else 'rgba(22,199,132,.12)',showlegend=False,legendgroup=bound['side']),row=2,col=1)
    for side in ('UPPER','LOWER'):
        a=[p for p in e['anchors'] if p['side']==side]
        if a: fig.add_trace(go.Scatter(x=pd.to_datetime([p['close_ms'] for p in a],unit='ms',utc=True),y=[p['value'] for p in a],mode='markers+text',text=[f"{p['value']:.1f}" for p in a],textposition='top center' if side=='UPPER' else 'bottom center',name='Anclajes '+side,marker=dict(size=8,color='#ef5267' if side=='UPPER' else '#16c784')),row=2,col=1)
        ctx=e['price_context'][side]['anchors']
        if ctx: fig.add_trace(go.Scatter(x=pd.to_datetime([p['close_ms'] for p in ctx],unit='ms',utc=True),y=[p['value'] for p in ctx],mode='markers+lines',line=dict(dash='dot',color='#8199b3'),name='Swings precio '+side),row=1,col=1)
    if show_post and show_transitions:
        events=[r for r in transitions if confirm<r['close_ms']<=end and r['value'] is not None and r['kind'] not in ('GAP','OUT_OF_DOMAIN','GEOMETRY_EXPIRED','COMPLETED')]
        if events: fig.add_trace(go.Scatter(x=pd.to_datetime([r['close_ms'] for r in events],unit='ms',utc=True),y=[r['value'] for r in events],mode='markers',text=[r['kind']+' '+r['side'] for r in events],hovertemplate='%{text}<br>%{x}<br>%{y:.2f}<extra></extra>',marker=dict(symbol='diamond',color='#eab308',size=9),name='Transiciones POST'),row=2,col=1)
    for level in (15,50,85): fig.add_hline(y=level,line_dash='dot',opacity=.35,row=2,col=1)
    fig.add_vline(x=pd.to_datetime(confirm,unit='ms',utc=True),line_dash='dash',line_color='#eab308')
    fig.update_yaxes(range=[0,100],row=2,col=1); fig.update_layout(template='plotly_dark',height=650,xaxis_rangeslider_visible=False,xaxis2_rangeslider_visible=False,margin=dict(l=10,r=10,t=15,b=15),legend=dict(orientation='h'))
    return fig


