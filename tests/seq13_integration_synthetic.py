# Synthetic flow fixture; no empirical claims or user-side writes.
import tempfile, pathlib, json
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_micro_sequential_v13 as s
from engine.live.data import quant_features_lux_micro_atlas as a
from engine.live.data import quant_features_lux_micro_v1 as v

import argparse
parser=argparse.ArgumentParser(description='Synthetic flow integration test, never a research result')
parser.add_argument('--root',type=pathlib.Path,default=a.ROOT)
src=parser.parse_args().root.resolve()
rng=np.random.default_rng(137)
with tempfile.TemporaryDirectory(prefix='seq13-synthetic-') as tmp:
    root=pathlib.Path(tmp)
    for n in ['atlas_manifest.json','price_manifest.json','bars_1m.csv.gz','structure_v12']:
        (root/n).symlink_to(src/n)
    p,meta=a.load_price(root)
    for day in range(v.ms(s.START),v.ms(s.END),s.DAY):
        base=root/'agg_days'/v.utc(day)[:10];base.mkdir(parents=True)
        f=p[p.close_ms.between(day+s.MIN,day+s.DAY)].copy().reset_index(drop=True)
        share=rng.uniform(.05,.95,len(f));f['buy_quote']=share*f.quote_volume;f['sell_quote']=(1-share)*f.quote_volume;f['delta_quote']=f.buy_quote-f.sell_quote
        f['valid']=rng.random(len(f))>.10;f['quality']=np.where(f.valid,'MATCH_LOCAL_STRICT','OHLCV_MISMATCH')
        cells=[]
        for side in ['buy','sell']:
            x=pd.DataFrame(dict(time_ms=f.close_ms-s.MIN+(0 if side=='buy' else 30000),close_ms=f.close_ms,side=side.upper(),quote=f[side+'_quote'],qty=f[side+'_quote']/f.close,records=1,max_trade=f[side+'_quote'],valid=f.valid,price_bin=1,vwap=f.close))
            cells.append(x)
        c=pd.concat(cells,ignore_index=True)
        f.loc[~f.valid,['buy_quote','sell_quote','delta_quote']]=np.nan
        a.atomic_csv(f,base/'flow1.csv.gz');a.atomic_csv(c,base/'cells.csv.gz')
        a.atomic_json(dict(version='MICRO_AGG_LOCAL_STRICT_V1',date=v.utc(day)[:10],price_sha256=meta['sha256'],valid_minutes=int(f.valid.sum()),valid_5m=int(f.valid.to_numpy().reshape(-1,5).all(axis=1).sum()),records=len(c),archive_sha256='SYNTHETIC_TEST_ONLY',hashes={n:v.sha(base/n) for n in ['flow1.csv.gz','cells.csv.gz']}),base/'manifest.json')
    man,out=s.run(root)
    print('SYNTHETIC INTEGRATION OK',man['matrix_rows'],man['opportunities'])
    # Test actual dashboard helper on result; price actual, flow synthetic.
    import sys
    sys.path.append('/usr/lib/python3/dist-packages')
    from dashboard.views.quant_features_lux_micro_sequential_v13_view import comparison,case_chart
    mx=pd.read_csv(out/'matrix.csv.gz');r=mx.iloc[0]
    z=mx[(mx.rule==r.rule)&(mx.direction==r.direction)&(mx.horizon==r.horizon)&(mx.tp==r.tp)&(mx.sl==r.sl)&(mx.cost==r.cost)&(mx.pulse==r.pulse)&(mx.period==r.period)]
    assert comparison(z).to_json()
    e=pd.read_csv(out/'events.csv.gz')
    assert case_chart(p,pd.read_csv(out/'minutes.csv.gz'),pd.read_csv(out/'flow5s.csv.gz'),e.iloc[100],True).to_json()
