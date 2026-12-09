"""Preserve V1.5.1 chart, add selected-scale structure projections and dual POST reference."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dashboard.views.quant_features_orderflow_v15_chart import chart as parent_chart
from engine.live.data.quant_features_orderflow_v15 import window
from engine.live.data.quant_features_confluence_v16 import structure_context,structure_at,reconfirmations

def chart(b,t,row,flow,show=False,pre=120,post=30,scale=48):
    fig,audit,x,_,_=parent_chart(b,t,row,flow,show,pre,post,True,False,False)
    lo,hi=window(t,row,show,pre,post);tt=t[lo:hi];bb=b[lo:hi];c=structure_context(bb,tt,x);dt=lambda z:pd.to_datetime(int(z),unit='ms',utc=True);idx={int(z):i for i,z in enumerate(tt)}
    records=[];seen=set();prev={};marks=[]
    for i in range(len(tt)):
        for sg in (1,-1):
            f,es=structure_at(c,i,scale,sg,details=True)
            for e in es:
                # Store last causal observation of each geometry in the visible window.
                key=(e['kind'],e['side'],e['pivot_ms'],e['prior_ms'],e['scale']);
                if key not in seen:seen.add(key);records.append(dict(e,observed_ms=int(tt[i])))
                else:
                    # Geometry may have matured since first known. Never extend a broken line.
                    for z in reversed(records):
                        if (z['kind'],z['side'],z['pivot_ms'],z['prior_ms'],z['scale'])==key:z.update(e);break
            for k,v in f.items():
                if k.startswith('p_') and v==1 and prev.get((sg,k))!=1:marks.append(dict(known_ms=int(tt[i]),side='SHORT' if sg==1 else 'LONG',pattern=k,cvd=float(x.close.iloc[i])))
                prev[sg,k]=v
    for e in records:
        if e['kind'] not in ('CVD_HORIZONTAL','CVD_TRENDLINE'):continue
        a=idx[max(e['known_ms'],e['observed_ms'])];end=idx[e['end_ms']];j=idx[e['pivot_ms']]
        if end<=a:continue
        k=idx[e['prior_ms']] if e['prior_ms'] is not None else j;slope=(e['value']-e['reference'])/(j-k) if j!=k else 0.
        fig.add_shape(type='line',x0=dt(tt[a]),x1=dt(tt[end]),y0=e['value']+slope*(a-j),y1=e['value']+slope*(end-j),line=dict(color='#d77575' if e['side']=='LONG' else '#54b98c',width=1,dash='dot' if not slope else 'dash'),opacity=.48,row=4,col=1)
    md=pd.DataFrame(marks)
    if len(md):
        for key,g in md.groupby('pattern'):
            fig.add_trace(go.Scatter(x=pd.to_datetime(g.known_ms,unit='ms',utc=True),y=g.cvd,mode='markers',name=key,marker=dict(size=7,symbol='diamond-open'),text=g.side,hovertemplate='%{x}<br>%{text}<extra></extra>'),row=4,col=1)
    post_table=reconfirmations(c,row) if show else pd.DataFrame()
    if len(post_table):
        fig.add_trace(go.Scatter(x=pd.to_datetime(post_table.known_ms,unit='ms',utc=True),y=[bb[idx[z],3] for z in post_table.known_ms],mode='markers',marker=dict(size=10,symbol='diamond-open',color='#e6ad55'),name='POST · extremo confirmado'),row=1,col=1)
    return fig,audit,x,pd.DataFrame(records),md,post_table
