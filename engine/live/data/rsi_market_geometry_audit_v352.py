"""Read-only retrospective classification of immutable V3.1 evidence.
python -m engine.live.data.rsi_market_geometry_audit_v352 --tf 1m --period 6 --output ...csv
"""
import argparse
import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from engine.live.data.rsi_market_registry import open_registry, registry_path, unpack
from engine.live.data.rsi_market_core import TF_MS, PERIODS
from engine.live.data.rsi_market_geometry_v352 import classify, flat_metrics, VERSION

METRICS=('tr14','first_impulse_tr','first_impulse_tr_per_bar','min_second_impulse_tr','min_extension_tr','min_close_extension_tr','min_close_rebound_tr','min_rsi_rebound','min_rsi_prominence','max_abs_offset_bars','confirm_recovery_tr','confirm_recovery_fraction','confirm_recovery_pct','confirm_delay_price_bars','confirm_delay_rsi_bars','rsi_at_confirmation')
FIELDS=('event_id','symbol','tf','period','kind','confirmed_ms','first_seen_ms','discovery','price_change_pct','rsi_change','first_rsi','all_extreme','geometry_version','geometry_family','geometry_flags',*METRICS)


def export(path, output, tf, period, low, high, start=None, end=None, symbol=None, all_extreme=False):
    if not 0<=low<high<=100: raise ValueError('invalid thresholds')
    sql='SELECT payload FROM events WHERE tf=? AND period=?'; args=[tf,period]
    for k,v,op in (('confirmed_ms',start,'>='),('confirmed_ms',end,'<'),('symbol',symbol,'=')):
        if v is not None: sql+=f' AND {k}{op}?';args.append(v)
    sql+=' ORDER BY confirmed_ms,event_id'
    counts=Counter(); flags=Counter(); output=Path(output)
    with open_registry(path) as conn:
        output.parent.mkdir(parents=True,exist_ok=True)
        with output.open('x',newline='',encoding='utf-8') as f:
            w=csv.DictWriter(f,fieldnames=FIELDS);w.writeheader()
            for row in conn.execute(sql,args):
                item=unpack(row['payload']);e=item['event']; vals=[a['rsi'] for a in e['anchors']]
                upper=e['kind'] in ('BEARISH_DIVERGENCE','UPPER_PLATEAU')
                checks=[v>=high if upper else v<=low for v in vals]
                if not (all(checks) if all_extreme or 'PLATEAU' in e['kind'] else checks[0]): continue
                g=classify(e,item['evidence']); counts[g['family']]+=1; flags.update(g['flags'])
                w.writerow(dict(**{k:e[k] for k in ('event_id','symbol','tf','period','kind','confirmed_ms','price_change_pct','rsi_change')},first_seen_ms=item['first_seen_ms'],discovery=item['discovery'],first_rsi=vals[0],all_extreme=all(checks),**flat_metrics(g)))
    return dict(version=VERSION,mode='RETROSPECTIVE_PRE_ONLY',tf=tf,period=period,low=low,high=high,all_extreme=all_extreme,start_ms=start,end_ms=end,symbol=symbol,events=sum(counts.values()),families=dict(counts),flags=dict(flags),output=str(output))


def date_ms(s):
    dt=datetime.fromisoformat(s.replace('Z','+00:00'))
    if dt.tzinfo is None: dt=dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp()*1000)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--registry',type=Path,default=registry_path()); p.add_argument('--output',type=Path,required=True)
    p.add_argument('--tf',choices=TF_MS,default='1m');p.add_argument('--period',type=int,choices=PERIODS,default=6)
    p.add_argument('--low',type=float,default=15);p.add_argument('--high',type=float,default=85)
    p.add_argument('--start',type=date_ms);p.add_argument('--end',type=date_ms);p.add_argument('--symbol',type=str.upper);p.add_argument('--all-extreme',action='store_true')
    a=p.parse_args()
    if a.start is not None and a.end is not None and a.start>=a.end: p.error('start must precede end')
    print(json.dumps(export(a.registry,a.output,a.tf,a.period,a.low,a.high,a.start,a.end,a.symbol,a.all_extreme),ensure_ascii=False,indent=2))

if __name__=='__main__': main()
