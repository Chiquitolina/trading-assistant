"""V1.3 price, volume anatomy and optional executed-trade footprint."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dashboard.views.quant_features_geometry_v12_chart import chart as geometry_chart,anchors

def chart(b,t,row,show_post=False,pre=80,post=30,relative=False):
    fig,audit=geometry_chart(b,t,row,show_post,pre,post);ix,_,_=anchors(b,t,row);a,j,v,k=ix
    times=pd.to_datetime(t[ix],unit='ms',utc=True);step=int(row.tf)*60000
    ref=float(row.get('volume_baseline_quote',np.nan));can_relative=relative and np.isfinite(ref) and ref>0
    for tr in fig.data:
        if tr.type=='bar':
            x=pd.to_datetime(tr.x,utc=True);ms=x.as_unit('ms').asi8 if hasattr(x,'as_unit') else x.asi8//1000000
            col=np.full(len(x),'#2979b9',dtype=object)
            col[(ms>=t[a])&(ms<=t[j])]='#6299ca';col[(ms>t[j])&(ms<=t[v])]='#e6ad55';col[(ms>t[v])&(ms<=t[k])]='#58a98b'
            tr.marker.color=col;tr.name='Volumen relativo' if can_relative else 'Volumen cotizado'
            if can_relative:tr.y=np.asarray(tr.y)/ref
    for start,end,color in [(t[a]-step,t[j],'#6299ca'),(t[j],t[v],'#e6ad55'),(t[v],t[k],'#58a98b')]:
        fig.add_vrect(x0=pd.to_datetime(start,unit='ms',utc=True),x1=pd.to_datetime(end,unit='ms',utc=True),fillcolor=color,opacity=.08,line_width=0,row=2,col=1)
    q=b[ix,5]/ref if can_relative else b[ix,5]
    fig.add_trace(go.Scatter(x=times,y=q,mode='markers+text',text=['Base','H1/L1','Valle/Rebote','H2/L2'],textposition='top center',marker=dict(color='#e6ad55',size=7),name='Anclas volumen'),row=2,col=1)
    if np.isfinite(ref) and ref>0:fig.add_hline(y=1 if can_relative else ref,line_dash='dot',line_color='#b5b5b5',row=2,col=1)
    fig.update_yaxes(title_text='Vol. / ref.' if can_relative else 'Vol. quote',row=2,col=1)
    return fig,audit

def overlay_footprint(fig,levels,tf):
    """Horizontal sell/buy bars at executed prices. Width normalized globally in view."""
    if levels.empty:return fig
    mx=float(levels[['buy_quote','sell_quote']].max().max());step=int(tf)*60000
    if mx<=0:return fig
    for field,sg,color,name in [('sell_quote',-1,'#e57373','Venta agresora'),('buy_quote',1,'#58c998','Compra agresora')]:
        xs=[];ys=[];hover=[];hx=[];hy=[]
        for r in levels.itertuples(index=False):
            q=getattr(r,field)
            if q<=0:continue
            # chart uses exclusive close as candle x; keep within half interval
            x=pd.to_datetime(r.close_ms,unit='ms',utc=True);end=x+pd.to_timedelta(sg*.43*step*q/mx,unit='ms')
            xs.extend([x,end,None]);ys.extend([r.price,r.price,None]);hx.append(end);hy.append(r.price);hover.append(f'{name}: {q:,.3f} quote')
        fig.add_trace(go.Scatter(x=xs,y=ys,mode='lines',line=dict(color=color,width=3),opacity=.9,hoverinfo='skip',name=name),row=1,col=1)
        fig.add_trace(go.Scatter(x=hx,y=hy,mode='markers',marker=dict(size=4,color=color),text=hover,hovertemplate='%{text}<br>Precio agrupado: %{y}<extra></extra>',name=name),row=1,col=1)
    return fig
