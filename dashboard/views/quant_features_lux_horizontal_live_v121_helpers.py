"""Pure display helpers; no I/O, no writes to detector or execution data."""
import math
import pandas as pd

MIN=60_000
STEP=30*MIN
COLS=['close_ms','open','high','low','close','volume','quote_volume']
STATE_PRIORITY={'CONTACTO_NUEVO':0,'APROXIMACION_NUEVA':1,'ACERCANDOSE':2,'CONTACTO_PERSISTENTE':3}

def cutoff(now):
    return ((now-5000)//STEP)*STEP

def finite(x):
    try: return math.isfinite(float(x))
    except (TypeError,ValueError): return False

def valid_rows(snapshot,now):
    if not snapshot or snapshot.get('version')!='UQ_LUX_HORIZONTAL_LIVE_V11' or not snapshot.get('source_ok'):
        return []
    if not -5000<=now-snapshot.get('created_ms',0)<=40000 or snapshot.get('cutoff_ms')!=cutoff(now):
        return []
    return [r for r in snapshot.get('rows',[]) if r.get('source')=='V2'
            and r.get('structure_ms')==cutoff(now) and finite(r.get('quote_ms'))
            and -5000<=now-r['quote_ms']<=60000 and finite(r.get('price')) and r['price']>0
            and finite(r.get('distance_pct'))]

def ranked_rows(rows,threshold,side='Todos',search='',new_only=False,comp_only=False):
    z=[r for r in rows if r['distance_pct']<=threshold and search.upper() in r['symbol']
       and (side=='Todos' or r['side']==side)
       and (not new_only or r['state'] in STATE_PRIORITY and STATE_PRIORITY[r['state']]<=1)
       and (not comp_only or finite(r.get('compression_2h')) and r['compression_2h']<=1)]
    return sorted(z,key=lambda r:(STATE_PRIORITY.get(r['state'],4),r['distance_pct'],r['symbol'],r['zone_id']))

def aggregate_candles(minute,tf=1):
    """Only exact contiguous, completed UTC minutes of the same segment."""
    fields=['start_ms','open','high','low','close','segment']
    if minute.empty:return pd.DataFrame(columns=fields)
    z=minute[minute.complete.astype(bool)].copy()
    if z.empty:return pd.DataFrame(columns=fields)
    z['period']=(z.minute_ms//(tf*MIN))*(tf*MIN)
    out=[]
    for (segment,t),g in z.groupby(['segment','period'],sort=True):
        g=g.sort_values('minute_ms')
        if g.minute_ms.tolist()!=list(range(int(t),int(t)+tf*MIN,MIN)):continue
        out.append((int(t),g.open.iloc[0],g.high.max(),g.low.min(),g.close.iloc[-1],segment))
    return pd.DataFrame(out,columns=fields).sort_values('start_ms')

def focus_limits(candles,bubbles,minute,selected=None):
    """Scale to observed prices, never autoscale to remote horizontal levels.
    A nearby chosen band may expand range at most one observed span."""
    vals=[]
    for frame in (candles,bubbles,minute):
        for c in ('low','high'):
            if c in frame:
                vals.extend(float(x) for x in frame[c] if finite(x) and x>0)
    if not vals:return None
    lo,hi=min(vals),max(vals)
    mid=(hi+lo)/2
    span=max(hi-lo,mid*.0006)
    lo=min(lo,mid-span/2);hi=max(hi,mid+span/2)
    if selected and selected['low']>=lo-span and selected['high']<=hi+span:
        lo=min(lo,selected['low']);hi=max(hi,selected['high'])
    pad=max((hi-lo)*.12,mid*.0001)
    return [max(mid*.000001,lo-pad),hi+pad]

def related_zones(zones,price,selected=None,n=2):
    out=[]
    for side in ('ARRIBA','ABAJO','EN_BANDA'):
        z=[g for g in zones if zone_side(g,price)==side]
        z.sort(key=lambda g:(max(g['low']-price,price-g['high'],0),abs(g['center']-price)))
        out+=z[:n]
    if selected and all(g['zone_id']!=selected['zone_id'] for g in out):out.append(selected)
    return out

def zone_side(g,price):
    return 'ARRIBA' if price<g['low'] else 'ABAJO' if price>g['high'] else 'EN_BANDA'

def diagnosis(minute,metrics,zone,row,now,live):
    """Experimental descriptive rule, not a validated trading signal.
    Only on a recent completed minute with 20 consecutive baseline minutes,
    current fresh matching structure, and the observed minute touching band."""
    result=dict(buy_pct=None,sell_pct=None,efficiency=None,move=None,relative=metrics.get('relative'),
                label='Flujo insuficiente para diagnóstico',tone='neutral',minute_ms=None)
    z=metrics.get('latest')
    if z is None:return result
    total=z['buy']+z['sell']
    if total<=0:return result
    result.update(buy_pct=100*z['buy']/total,sell_pct=100*z['sell']/total,move=z['move_bps'],minute_ms=z['minute_ms'])
    g=minute[(minute.minute_ms==z['minute_ms'])&minute.complete.astype(bool)]
    if len(g)!=1:return result
    m=g.iloc[0];span=float(m.high-m.low)
    eff=abs(float(m.close-m.open))/span if span>0 else 0.
    result['efficiency']=min(1.,max(0.,eff))*100
    rel=metrics.get('relative')
    result['label']='Flujo observado · sin clasificación'
    if not live or not zone or not row or row.get('zone_id')!=zone['zone_id'] or row.get('structure_ms')!=cutoff(now):
        return result
    if now-(z['minute_ms']+MIN)>2*MIN or max(zone['first_seen_ms'],row['structure_ms'])>z['minute_ms']:return result
    if row['side']!='EN_BANDA' and row['distance_pct']>.15:return result
    if m.low>zone['high'] or m.high<zone['low']:return result
    if not finite(rel):
        result['label']='Esperando 20 minutos previos continuos';return result
    if rel<2 or eff>.25 or abs(z['move_bps'])>2:return result
    # Current side is unambiguous outside a band; inside a band, use the
    # observed minute open (not future side or invented prior arrival).
    side=row['side']
    if side=='EN_BANDA':side=zone_side(zone,float(m.open))
    if side=='ARRIBA' and m.open<zone['low'] and result['buy_pct']>=65:
        result.update(label='Posible absorción de compras en resistencia',tone='watch')
    elif side=='ABAJO' and m.open>zone['high'] and result['sell_pct']>=65:
        result.update(label='Posible absorción de ventas en soporte',tone='watch')
    return result
