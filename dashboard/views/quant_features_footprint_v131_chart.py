"""Focused executed-trade footprint; no changes to V1.3 reconciliation or events."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

SELL='#e87982'; BUY='#55cda0'; NEUTRAL='#9ba9bc'

def focus_window(t,row,show,pre,post,focus,n):
    t=np.asarray(t,dtype='int64')
    def idx(key):
        x=int(row[key]); i=int(np.searchsorted(t,x))
        if i==len(t) or t[i]!=x:raise ValueError('Ancla ausente: '+key)
        return i
    i,a,c=idx('close_ms'),idx('base_ms'),idx(focus)
    lo=max(0,min(a,i-int(pre)+1)); hi=min(len(t),i+1+(int(post) if show else 0))
    if not 1<=n<=30 or not lo<=c<hi:raise ValueError('Ventana fuera de los límites visibles')
    left=max(lo,min(c-n//2,hi-n));return left,min(hi,left+n)

def detail_chart(b,t,row,levels,cov,nlevels=12,scale='global',labels=False,show_post=False):
    b=np.asarray(b,dtype=float);t=np.asarray(t,dtype='int64');n=len(t)
    if not 1<=n<=30 or len(b)!=n or not 2<=nlevels<=24 or scale not in ('global','candle'):raise ValueError('Configuración footprint inválida')
    if not show_post and np.any(t>int(row.close_ms)):raise ValueError('POST no autorizado')
    if len(set(t))!=n or not np.all(np.diff(t)>0):raise ValueError('Timestamps inválidos')
    if set(cov.close_ms)!=set(t) or cov.close_ms.duplicated().any():raise ValueError('Cobertura no alineada')
    cv=cov.set_index('close_ms').loc[t].reset_index(); valid=cv.status.eq('RECONCILED_1PCT').to_numpy()
    ix={int(v):i for i,v in enumerate(t)};good=set(t[valid]);f=levels.copy()
    if not set(f.close_ms).issubset(good):raise ValueError('Niveles sin reconciliación')
    if len(f) and (not np.isfinite(f[['price','buy_quote','sell_quote']]).all().all() or (f[['buy_quote','sell_quote']]<0).any().any()):raise ValueError('Niveles inválidos')
    max_global=float(f[['buy_quote','sell_quote']].max().max()) if len(f) else 0.
    max_by=f.groupby('close_ms')[['buy_quote','sell_quote']].max().max(axis=1).to_dict()
    fig=make_subplots(rows=2,cols=1,shared_xaxes=True,row_heights=[.79,.21],vertical_spacing=.06,subplot_titles=('Volumen negociado por nivel de precio (USDT)','Delta agresor (%)'))
    prange=np.nanmax(b[:,1])-np.nanmin(b[:,2]); pad=max(prange*.015,abs(np.nanmedian(b[:,3]))*1e-7,1e-12)
    # Narrow, explicitly sized candle bodies leave room for both sides of the footprint.
    for i,r in enumerate(b):
        if not np.isfinite(r[:4]).all():continue
        o,h,l,c=r[:4]; color=BUY if c>=o else SELL
        fig.add_shape(type='line',x0=i,x1=i,y0=l,y1=h,line=dict(color=color,width=1.4),row=1,col=1)
        fig.add_shape(type='rect',x0=i-.065,x1=i+.065,y0=min(o,c)-pad*.06,y1=max(o,c)+pad*.06,line=dict(color=color,width=1),fillcolor=color,opacity=.80,row=1,col=1)
    fig.add_trace(go.Scatter(x=np.arange(n),y=b[:,3],mode='markers',marker=dict(size=7,color='rgba(0,0,0,0)'),customdata=b[:,:4],hovertemplate='O %{customdata[0]:.8g}<br>H %{customdata[1]:.8g}<br>L %{customdata[2]:.8g}<br>C %{customdata[3]:.8g}<extra>Vela</extra>',showlegend=False),row=1,col=1)
    for field,sign,color,name in [('sell_quote',-1,SELL,'Venta agresora'),('buy_quote',1,BUY,'Compra agresora')]:
        widths=[];bases=[];ys=[];heights=[];custom=[];texts=[]
        for r in f.itertuples(index=False):
            i=ix[int(r.close_ms)];q=float(getattr(r,field));den=max_global if scale=='global' else max_by[int(r.close_ms)]
            if q<=0 or den<=0:continue
            widths.append(sign*.36*q/den);bases.append(i+sign*.10);ys.append(r.price);heights.append(max((b[i,1]-b[i,2])/nlevels*.82,pad*.10));custom.append([pd.to_datetime(r.close_ms,unit='ms',utc=True).strftime('%d/%m %H:%M UTC'),q,r.buy_quote-r.sell_quote]);texts.append(f'{q/1000:.1f}k' if q>=1000 else f'{q:.0f}')
        if widths:fig.add_trace(go.Bar(x=widths,base=bases,y=ys,width=heights,orientation='h',marker=dict(color=color,line=dict(width=0)),name=name,opacity=.9,customdata=custom,hovertemplate='%{customdata[0]}<br>Precio %{y:.8g}<br>Volumen %{customdata[1]:,.2f} USDT<br>Delta nivel %{customdata[2]:,.2f}<extra>'+name+'</extra>',text=texts if labels and n<=8 and nlevels<=12 else None,textposition='inside',insidetextanchor='end',textfont=dict(size=10)),row=1,col=1)
    delta=cv.delta_pct.to_numpy(dtype=float);delta[~valid]=np.nan
    fig.add_trace(go.Bar(x=np.arange(n),y=delta,marker_color=[BUY if v>=0 else SELL for v in delta],name='Delta %',customdata=cv[['buy_quote','sell_quote','delta_quote']].to_numpy(),hovertemplate='Delta %{y:.2f}%<br>Compras %{customdata[0]:,.2f}<br>Ventas %{customdata[1]:,.2f}<br>Delta %{customdata[2]:,.2f} USDT<extra></extra>'),row=2,col=1)
    for i in np.flatnonzero(~valid):fig.add_vrect(x0=i-.48,x1=i+.48,fillcolor=NEUTRAL,opacity=.09,line_width=0,row='all',col=1)
    labels_by={int(row[k]):lab for k,lab in [('base_ms','Base'),('anchor_ms','H1' if row.direction=='SHORT' else 'L1'),('valley_ms','Valle' if row.direction=='SHORT' else 'Rebote'),('h2_ms','H2' if row.direction=='SHORT' else 'L2')]}
    ticks=[pd.to_datetime(v,unit='ms',utc=True).strftime('%d/%m<br>%H:%M')+('<br>'+labels_by[v] if v in labels_by else '')+('<br>Sin datos' if not valid[i] else '') for i,v in enumerate(t)]
    if int(row.close_ms) in ix:
        k=ix[int(row.close_ms)];fig.add_vline(x=k+.48,line_dash='dash',line_color='#e6ad55',row='all',col=1)
    fig.update_xaxes(range=[-.52,n-.48],tickmode='array',tickvals=list(range(n)),ticktext=ticks,showticklabels=True,row=2,col=1)
    fig.update_xaxes(range=[-.52,n-.48],showticklabels=False,row=1,col=1)
    fig.update_yaxes(title_text='Precio',range=[np.nanmin(b[:,2])-pad*2,np.nanmax(b[:,1])+pad*2],row=1,col=1)
    fig.update_yaxes(title_text='Delta %',range=[-105,105],zeroline=True,row=2,col=1)
    fig.update_layout(barmode='overlay',height=780 if nlevels<=16 else 960,template='plotly_dark',margin=dict(l=55,r=25,t=75,b=85),legend=dict(orientation='h',y=1.10),hovermode='closest',dragmode='zoom')
    return fig
