"""Read-only 30m market context, short activation breadth during study window."""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_short_v1 as sh
from engine.live.data import quant_features_lux_horizontal_v33 as v33
from engine.live.data import quant_features_lux_horizontal_v32 as v32
VERSION='UQ_LUX_SHORT_V1_CONTEXT'
def run(a):
    p=Path(a.run);m=json.loads((p/'summary.json').read_text());pl=m['plan'];src=Path(pl['parent']);pm=json.loads((src/'summary.json').read_text())
    if m['version']!=sh.VERSION or m['phase']!='COMPLETE' or v32.hashfile(src/'summary.json')!=pl['parent_sha256']:raise ValueError('Parent mismatch')
    e=v33.checked(p,m,'events.csv.gz');c=v33.context(src,pm);c=c[c.close_ms.ge(pl['start_ms'])&c.close_ms.lt(pl['end_ms'])].copy()
    c['short_activation_symbols']=c.close_ms.map(e.groupby('signal_ms').symbol.nunique()).fillna(0).astype(int)
    c['short_vol4_symbols']=c.close_ms.map(e[e.volume_ratio>=4].groupby('signal_ms').symbol.nunique()).fillna(0).astype(int)
    c['short_activation_pct']=100*c.short_activation_symbols/len(pl['symbols']);c['short_vol4_activation_pct']=100*c.short_vol4_symbols/len(pl['symbols']);c['short_universe_n']=len(pl['symbols']);c['market_context_universe_n']=len(pm['symbols']);c['available_ms']=c.close_ms
    out=Path(a.out);out.mkdir(parents=True,exist_ok=False);c.to_csv(out/'context.csv.gz',index=False)
    v32.write_json(out/'summary.json',dict(version=VERSION,phase='COMPLETE',parent_sha256=v32.hashfile(p/'summary.json'),hashes={'context.csv.gz':v32.hashfile(out/'context.csv.gz')}));print(VERSION+'_COMPLETE',len(c))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--out',required=True);run(p.parse_args())
