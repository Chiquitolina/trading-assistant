"""V1.5 synchronized chart and causal annotations."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dashboard.views.quant_features_orderflow_v14_chart import chart as parent_chart
from engine.live.data.quant_features_orderflow_v15 import align,window,scan,evolution


def chart(b,t,row,flow,show=False,pre=80,post=30,relative=True,structures=True,mechanisms=True):
    lo,hi=window(t,row,show,pre,post);tt=t[lo:hi];bb=b[lo:hi]
    source=flow[flow.close_ms.le(int(tt[-1]))].copy()
    x=align(tt,source,int(row.tf));ev=scan(bb,tt,x)
    fig,audit,_=parent_chart(b,t,row,source,show,pre,post,relative)
    cv=next(tr for tr in fig.data if tr.type=='candlestick' and tr.yaxis=='y4')
    cv.open=x.open;cv.high=x.high;cv.low=x.low;cv.close=x.close
    dt=lambda v:pd.to_datetime(int(v),unit='ms',utc=True)
    seg=x.segment.to_numpy();idx={int(v):i for i,v in enumerate(tt)}
    for i in range(len(tt)):
        if np.isfinite(seg[i]) and (i==0 or not np.isfinite(seg[i-1]) or seg[i]!=seg[i-1]):
            fig.add_trace(go.Scatter(x=[dt(tt[i])],y=[x.open.iloc[i]],mode='markers',marker=dict(color='#e6ad55',symbol='diamond-open',size=9),name='Inicio segmento CVD',showlegend=not any(z.name=='Inicio segmento CVD' for z in fig.data),hovertemplate='Inicio de segmento; no comparable con el anterior<extra></extra>'),row=4,col=1)
    # Shade runs of missing data only on order-flow panels, not valid price/RSI.
    bad=~x.valid.to_numpy();edges=np.flatnonzero(np.diff(np.r_[False,bad,False]))
    for l,r in zip(edges[::2],edges[1::2]):
        for rr in (4,5):fig.add_vrect(x0=dt(tt[l]-int(row.tf)*30000),x1=dt(tt[r-1]+int(row.tf)*30000),fillcolor='#9ba9bc',opacity=.12,line_width=0,row=rr,col=1)
    # Mark pivots at confirmation time; hover states physical pivot timestamp.
    if structures:
        for side,col in [('SHORT','#e87982'),('LONG','#55cda0')]:
            piv=ev[(ev.detector=='CVD_PIVOT')&(ev.side==side)]
            if len(piv):fig.add_trace(go.Scatter(x=pd.to_datetime(piv.known_ms,unit='ms',utc=True),y=[x.close.iloc[idx[v]] for v in piv.known_ms],mode='markers',marker=dict(symbol='triangle-down' if side=='SHORT' else 'triangle-up',color=col,size=8),name='Pivote CVD confirmado '+side,customdata=np.column_stack([pd.to_datetime(piv.pivot_ms,unit='ms',utc=True).astype(str),piv.cvd]),hovertemplate='Confirmación %{x}<br>Pivote %{customdata[0]}<br>CVD pivote %{customdata[1]}<extra></extra>'),row=4,col=1)
            # Lines appear only once known, project from confirmation, stop at next level/gap/40 bars.
            for detector in ('CVD_PIVOT','CVD_TRENDLINE'):
                z=ev[(ev.detector==detector)&(ev.side==side)].reset_index(drop=True)
                for k,r in z.iterrows():
                    a=idx[int(r.known_ms)];j=idx[int(r.pivot_ms)];end=min(len(tt)-1,j+40,idx[int(z.known_ms.iloc[k+1])]-1 if k+1<len(z) else len(tt)-1)
                    while end>a and not np.all(seg[a:end+1]==seg[a]):end-=1
                    if end<=a:continue
                    slope=0. if detector=='CVD_PIVOT' else (r.cvd-r.prior_cvd)/(j-idx[int(r.prior_ms)])
                    if detector=='CVD_PIVOT':
                        crosses=np.flatnonzero((x.close.iloc[a+1:end+1].to_numpy()-r.cvd)*(1 if side=='SHORT' else -1)>0)
                        if len(crosses):end=a+1+int(crosses[0])
                    fig.add_shape(type='line',x0=dt(tt[a]),x1=dt(tt[end]),y0=r.cvd+slope*(a-j),y1=r.cvd+slope*(end-j),line=dict(color=col,width=1,dash='dot' if slope==0 else 'dash'),opacity=.55,row=4,col=1)
    if mechanisms:
        for name,color,symbol in [('PRICE_CVD_DIVERGENCE','#af8ed6','diamond'),('TRIPLE_DIVERGENCE','#e6ad55','star'),('CVD_STRUCTURAL_BREAK','#86a8d5','x'),('CVD_EXHAUSTION','#e87982','circle-open'),('DYNAMIC_ABSORPTION_PROXY','#f1a64e','square-open')]:
            z=ev[ev.detector==name]
            if len(z):fig.add_trace(go.Scatter(x=pd.to_datetime(z.known_ms,unit='ms',utc=True),y=[x.close.iloc[idx[v]] for v in z.known_ms],mode='markers',marker=dict(color=color,symbol=symbol,size=10),name=name,customdata=np.column_stack([z.side,pd.to_datetime(z.pivot_ms,unit='ms',utc=True).astype(str)]),hovertemplate='%{x}<br>%{customdata[0]}<br>Pivote: %{customdata[1]}<extra></extra>'),row=4,col=1)
    post_table=evolution(bb,tt,x,row) if show else pd.DataFrame()
    if show and not post_table.empty:
        z=post_table[post_table.reconfirmation.ne('')]
        if len(z):fig.add_trace(go.Scatter(x=pd.to_datetime(z.close_ms,unit='ms',utc=True),y=[bb[idx[v],3] for v in z.close_ms],mode='markers',marker=dict(color='#e6ad55',size=10,symbol='diamond-open'),name='POST · nuevo extremo confirmado',text=z.reconfirmation,hovertemplate='%{x}<br>%{text}<extra></extra>'),row=1,col=1)
    fig.update_xaxes(range=[dt(tt[0]-int(row.tf)*30000),dt(tt[-1]+int(row.tf)*30000)],rangeslider_visible=False)
    fig.update_layout(height=1220,legend=dict(orientation='h',y=-.08),margin=dict(l=85,r=25,t=35,b=110))
    return fig,audit,x,ev,post_table
