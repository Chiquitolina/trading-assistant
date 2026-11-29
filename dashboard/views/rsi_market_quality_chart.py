"""Shared plot builder for live and archived events. No Streamlit dependency."""
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from engine.live.data.rsi_market_core import TF_MS
from engine.live.data.rsi_market_quality import UPPER, quality, pre_series, rsi_pivots


def figure(event,bars,low,high,post=(),pre_count=20,post_count=0,anchors=True,swings=True,band=True,extend=False,labels=True,confirmations=False,post_rsi=True,post_swings=False,post_structures=True):
    pre,times=pre_series(event,bars); step=TF_MS[event['tf']]; end=event['confirmed_ms']
    audit=quality(event,pre,low,high); contacts=audit['contacts']; earliest=min(min(a['rsi_ms'],a['price_ms']) for a in contacts)
    start=max(times[0],earliest-pre_count*step)
    pre=[b for b,t in zip(pre,times) if t>=start]
    # Only consecutive closed POST from the confirmation; never interpolate gaps.
    after=[]
    for b in post:
        if len(after)>=post_count: break
        t=b['timestamp']+step
        if t<=end: continue
        if t!=end+(len(after)+1)*step: break
        after.append(b)
    dt=lambda t:pd.to_datetime(t,unit='ms',utc=True).to_pydatetime()
    frame=pd.DataFrame(pre); frame['time']=pd.to_datetime(frame.timestamp+step,unit='ms',utc=True)
    fig=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.62,.38],vertical_spacing=.07)
    def candles(frame,name):
        fig.add_trace(go.Candlestick(x=frame.time,open=frame.open,high=frame.high,low=frame.low,close=frame.close,name=name),row=1,col=1)
    candles(frame,'Precio PRE')
    if after:
        f=pd.DataFrame(after); f['time']=pd.to_datetime(f.timestamp+step,unit='ms',utc=True); candles(f,'Precio POST')
        fig.add_vrect(x0=dt(end),x1=f.time.iloc[-1].to_pydatetime(),fillcolor='#16a878',opacity=.07,line_width=0)
    fig.add_trace(go.Scatter(x=frame.time,y=frame.rsi,name=f'RSI {event["period"]} PRE',line=dict(color='#a58adb'),connectgaps=False),row=2,col=1)
    if after and post_rsi:
        known=[]
        for bar in after:
            if bar.get('rsi') is None: break
            known.append(bar)
        if known:
            from engine.live.data.rsi_market_post_rsi import observations
            fig.add_trace(go.Scatter(x=[dt(end)]+[dt(b['timestamp']+step) for b in known],y=[frame.rsi.iloc[-1]]+[b['rsi'] for b in known],name=f'RSI {event["period"]} POST',line=dict(color='#a58adb'),connectgaps=False),row=2,col=1)
            follow=observations(event,bars,known,low,high)
            if post_swings:
                for side,symbol in [('HIGH','triangle-down'),('LOW','triangle-up')]:
                    pts=[p for p in follow['pivots'] if p['side']==side]
                    fig.add_trace(go.Scatter(x=[dt(p['close_ms']) for p in pts],y=[p['rsi'] for p in pts],mode='markers',name=f'Pivotes POST {side}',marker=dict(symbol=symbol,size=8,color='#e9d8a6')),row=2,col=1)
            if post_structures:
                bytime={b['timestamp']+step:b for b in known}
                for k,name,c in [('trendline_break_ms','Cruce directriz','#eab308'),('plateau_break_ms','Cruce banda','#eab308'),('reentry_ms','Reingreso extremo','#38bdf8'),('rsi_invalidation_ms','Invalidación RSI','#f97316'),('adverse_price_close_break_ms','Ruptura precio adversa','#f97316')]:
                    t=follow[k]
                    if t in bytime:
                        row=1 if k=='adverse_price_close_break_ms' else 2
                        fig.add_trace(go.Scatter(x=[dt(t)],y=[bytime[t]['close' if row==1 else 'rsi']],mode='markers',name=name,marker=dict(symbol='diamond',size=10,color=c)),row=row,col=1)
                for n,e in enumerate(follow['second_divergences']):
                    for row,xk,yk in [(1,'price_close_ms','price'),(2,'rsi_close_ms','rsi')]:
                        fig.add_trace(go.Scatter(x=[dt(a[xk]) for a in e['anchors']],y=[a[yk] for a in e['anchors']],mode='lines+markers',name='Divergencia posterior',showlegend=n==0 and row==2,line=dict(color='#38bdf8',dash='dash')),row=row,col=1)
                for level in follow['levels']:
                    fig.add_shape(type='rect',x0=dt(level['contacts'][0]['close_ms']),x1=dt(known[-1]['timestamp']+step),y0=level['low'],y1=level['high'],fillcolor='#38bdf8',opacity=.15,line=dict(color='#38bdf8',width=1),row=2,col=1)
    upper=event['kind'] in UPPER; color='#f04465' if upper else '#16c784'
    if swings:
        for side,symbol,c in [('HIGH','triangle-down','#e9a8b3'),('LOW','triangle-up','#8de1c0')]:
            pts=[p for p in rsi_pivots(event,bars) if p['side']==side and p['close_ms']>=start]
            fig.add_trace(go.Scatter(x=[dt(p['close_ms']) for p in pts],y=[p['rsi'] for p in pts],mode='markers',name=f'Pivotes RSI {side} confirmados PRE',marker=dict(symbol=symbol,size=7,color=c),customdata=[dt(p['confirmed_ms']).isoformat() for p in pts],hovertemplate='RSI %{y:.2f}<br>Confirmado %{customdata}<extra></extra>'),row=2,col=1)
    if anchors:
        for row,xkey,ykey,labelkey in [(1,'price_ms','price','price_label'),(2,'rsi_ms','rsi','rsi_label')]:
            text=[f'{p[labelkey]} · {p[ykey]:.2f}' if row==2 else p[labelkey] for p in contacts]
            fig.add_trace(go.Scatter(x=[dt(p[xkey]) for p in contacts],y=[p[ykey] for p in contacts],mode='lines+markers+text' if labels else 'lines+markers',text=text,textposition='top center' if upper else 'bottom center',name='Anclajes originales '+('precio' if row==1 else 'RSI'),line=dict(color=color,dash='dash',width=2),marker=dict(size=9),customdata=[p['offset_bars'] for p in contacts],hovertemplate='%{x}<br>%{y:.6g}<br>Desfase precio–RSI: %{customdata} velas<extra></extra>'),row=row,col=1)
    if band and 'PLATEAU' in event['kind']:
        vals=[a['rsi'] for a in event['anchors']]; lo,hi=min(vals),max(vals)
        fig.add_shape(type='rect',x0=dt(contacts[0]['rsi_ms']),x1=dt(end),y0=lo,y1=hi,fillcolor=color,opacity=.14,line=dict(color=color,width=1),row=2,col=1)
        if lo==hi: fig.add_shape(type='line',x0=dt(contacts[0]['rsi_ms']),x1=dt(end),y0=lo,y1=hi,line=dict(color=color,width=2),row=2,col=1)
    if extend:
        a,b=contacts[0],contacts[-1]; stop=end+(len(after)*step)
        slope=(b['rsi']-a['rsi'])/(b['rsi_ms']-a['rsi_ms']); y=b['rsi']+slope*(stop-b['rsi_ms'])
        if y>100 or y<0:
            limit=100 if y>100 else 0; stop=int(b['rsi_ms']+(limit-b['rsi'])/slope); y=limit
        if stop>b['rsi_ms']:
            fig.add_trace(go.Scatter(x=[dt(b['rsi_ms']),dt(stop)],y=[b['rsi'],y],mode='lines',line=dict(color=color,dash='dot'),name='Proyección geométrica RSI (no pronóstico)'),row=2,col=1)
    if confirmations:
        for p in contacts:
            fig.add_vline(x=dt(p['confirmed_ms']),line_color='#899ab3',line_dash='dot',opacity=.55)
    for level in (low,50,high): fig.add_hline(y=level,line_dash='dot',row=2,col=1)
    fig.add_vline(x=dt(end),line_dash='dash',line_color='#eab308')
    fig.update_yaxes(range=[0,100],row=2,col=1)
    fig.update_xaxes(rangeslider_visible=False,range=[dt(start-step),dt(end+(len(after)+1)*step)])
    fig.update_layout(template='plotly_dark',height=680,margin=dict(l=10,r=10,t=25,b=10),legend=dict(orientation='h',y=-.13),hovermode='closest')
    return fig,audit
