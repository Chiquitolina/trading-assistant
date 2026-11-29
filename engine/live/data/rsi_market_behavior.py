"""V3.3.2 read-only behavior cohorts. Fixed landmark from confirmation, descriptive only."""
from collections import defaultdict
from statistics import mean
from engine.live.data.rsi_market_core import TF_MS
from engine.live.data.rsi_market_lifecycle import HORIZONS
from engine.live.data.rsi_market_registry import event_filter, unpack

LABELS={
    'trendline':'Cruce directriz RSI', 'plateau':'Cruce banda meseta',
    'second':'Segunda divergencia', 'invalid':'Invalidación RSI',
    'price':'Ruptura adversa precio', 'extreme':'Reingreso extremo (85/15)',
    'resistance':'Nueva resistencia RSI', 'support':'Nuevo soporte RSI',
}
FIELDS={'trendline':'trendline_break_ms','plateau':'plateau_break_ms',
        'invalid':'rsi_invalidation_ms','price':'adverse_price_close_break_ms','extreme':'reentry_ms'}
MAX_COHORT=20000


def coverage(conn):
    tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {'post_rsi_seed','post_rsi_followup','post_tracking'}<=tables: return []
    return [dict(r) for r in conn.execute('''SELECT e.tf,COUNT(*) total,
      COUNT(s.event_id) seeds,COUNT(f.event_id) followups,
      SUM(CASE WHEN t.event_id IS NULL THEN 1 ELSE 0 END) no_price_tracking,
      SUM(CASE WHEN t.event_id IS NOT NULL AND (f.event_id IS NULL OR t.contiguous>f.contiguous OR t.state!=f.state) THEN 1 ELSE 0 END) queued,
      SUM(CASE WHEN f.origin='UNAVAILABLE' THEN 1 ELSE 0 END) unavailable,
      SUM(CASE WHEN f.state='COMPLETED' AND f.origin IN ('ORIGINAL_SEED','RECONSTRUCTED_VERIFIED') THEN 1 ELSE 0 END) completed_rsi
      FROM events e LEFT JOIN post_tracking t ON e.event_id=t.event_id
      LEFT JOIN post_rsi_seed s ON e.event_id=s.event_id LEFT JOIN post_rsi_followup f ON e.event_id=f.event_id GROUP BY e.tf''')]


def classify(event, payload, origin, horizon):
    """Known positive within horizon; negative only if full continuous RSI observed.
    Missing/censored is unknown. Plateau is N/A for divergence. No future timestamps used.
    """
    end=event['confirmed_ms']; step=TF_MS[event['tf']]; cutoff=end+horizon*step
    obs=(payload or {}).get('observations') if origin in ('ORIGINAL_SEED','RECONSTRUCTED_VERIFIED') else None
    obs=obs or {}; n=min(120,obs.get('bars',0),len((payload or {}).get('values',[])))
    full=n>=horizon; stop=end+min(n,horizon)*step
    def first(xs): return min((v for v in xs if isinstance(v,int) and end<v<=stop),default=None)
    times={k:first([obs.get(v)]) for k,v in FIELDS.items()}
    times['second']=first([x['confirmed_ms'] for x in obs.get('second_divergences',[])])
    for k in ('resistance','support'):
        times[k]=first([x['confirmed_ms'] for x in obs.get('levels',[]) if x['side']==k.upper()])
    out=dict(rsi_bars=n,horizon_rsi_complete=full,already_beyond_at_confirmation=obs.get('trendline_already_beyond_at_confirmation'),extreme_at_confirmation=obs.get('extreme_at_confirmation'))
    for k,t in times.items():
        applicable=k!='plateau' or 'PLATEAU' in event['kind']
        out[k]='NA' if not applicable else 'YES' if t is not None else 'NO' if full else 'UNKNOWN'
        out[k+'_ms']=t
        out[k+'_bar']=(t-end)//step if t is not None else None
    # Ties are simultaneous, not ordered. First occurrence per behavior only.
    groups=defaultdict(list)
    for k,t in times.items():
        if t is not None: groups[t].append(k)
    out['sequence']=' → '.join(f'{(t-end)//step}: '+ ' + '.join(sorted(ks)) for t,ks in sorted(groups.items()))
    return out


def cohort(conn,start,end,horizon,**filters):
    if horizon not in HORIZONS: raise ValueError('Invalid horizon')
    where,args=event_filter(start,end,**filters)
    total=conn.execute('SELECT COUNT(*) FROM events'+where,args).fetchone()[0]
    if total>MAX_COHORT: raise ValueError(f'{total} candidatos: acotá filtros a {MAX_COHORT} o menos; no se recorta la muestra.')
    tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {'post_rsi_followup','post_metrics','post_tracking'}<=tables: return []
    # Filter before joining, so existing indexed PRE filters remain identical to Registry.
    q='''WITH selected AS (SELECT event_id,symbol,tf,period,kind,confirmed_ms,first_seen_ms,observed_close_ms,first_rsi,min_rsi,max_rsi,price_change_pct,rsi_change FROM events'''+where+''')
      SELECT e.*, f.origin, f.state AS followup_state,f.payload AS followup_payload,
      t.state AS price_state,t.contiguous AS price_bars,
      m.directional_return,m.mfe,m.mae
      FROM selected e LEFT JOIN post_rsi_followup f ON e.event_id=f.event_id
      LEFT JOIN post_tracking t ON e.event_id=t.event_id
      LEFT JOIN post_metrics m ON e.event_id=m.event_id AND m.horizon=?
      ORDER BY e.first_seen_ms DESC,e.event_id'''
    result=[]
    for r in conn.execute(q,[*args,horizon]):
        d=dict(r); blob=d.pop('followup_payload'); d['origin']=d['origin'] or 'PENDING'; d['followup_state']=d['followup_state'] or 'PENDING'
        d['discovery']='ON_CONFIRMATION_CLOSE' if d['confirmed_ms']==d['observed_close_ms'] else 'LATE_OBSERVATION'
        d['horizon']=horizon
        d.update(classify(d,unpack(blob) if blob else None,d['origin'],horizon))
        result.append(d)
    return result


def matches(row,behaviors,mode='ALL',wanted='YES'):
    if not behaviors: return True
    if mode=='SEQUENCE':
        ts=[row[k+'_ms'] for k in behaviors]
        return all(t is not None for t in ts) and all(a<b for a,b in zip(ts,ts[1:]))
    hits=[row[k]==wanted for k in behaviors]
    return any(hits) if mode=='ANY' else all(hits)


def compare(rows,behaviors,mode=None,wanted="YES"):
    """Separate observed/no/unknown and TF/RSI/mechanism/discovery. Only mature RSI cohort for return comparisons."""
    groups=defaultdict(list)
    for r in rows:
        for k in behaviors:
            # Partial observed positives are also censored for fair same-horizon comparison.
            status=r[k] if r['horizon_rsi_complete'] or r[k]=='NA' else 'UNKNOWN'
            groups[(r['tf'],r['period'],r['kind'],r['discovery'],k,status)].append(r)
        if mode and len(behaviors)>1:
            # Joint condition is descriptive; do not compare partially observed outcomes.
            if not r['horizon_rsi_complete']: status='UNKNOWN'
            elif any(r[k]=='NA' for k in behaviors): status='NA'
            else: status='YES' if matches(r,behaviors,mode,wanted) else 'NO'
            groups[(r['tf'],r['period'],r['kind'],r['discovery'],f'COMBO {mode} {wanted}: '+','.join(behaviors),status)].append(r)
    out=[]
    for (tf,p,kind,discovery,k,status),rs in sorted(groups.items()):
        valid=[r for r in rs if status in ('YES','NO') and r['directional_return'] is not None and r['mfe'] is not None and r['mae'] is not None]
        out.append(dict(tf=tf,period=p,kind=kind,discovery=discovery,behavior=k,status=status,events=len(rs),evaluated=len(valid),avg_return=mean(r['directional_return'] for r in valid) if valid else None,avg_mfe=mean(r['mfe'] for r in valid) if valid else None,avg_mae=mean(r['mae'] for r in valid) if valid else None,positive_pct=100*mean(r['directional_return']>0 for r in valid) if valid else None))
    return out
