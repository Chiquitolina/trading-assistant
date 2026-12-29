"""Convert previous lab result directory to immutable Parquet tables."""
from pathlib import Path
import json, hashlib, shutil, argparse
import pandas as pd

ROOT = Path(__file__).resolve().parent
def convert(src, out):
    out.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for p in sorted(src.glob('*.csv')):
        name = p.stem.replace('-2026-11','')
        d = pd.read_csv(p)
        d.to_parquet(out / (name+'.parquet'), index=False, compression='zstd')
        manifest[name] = {'rows':len(d),'source':p.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    for p in sorted(src.glob('*.parquet')):
        name = p.stem.replace('-2026-11','')
        shutil.copyfile(p,out/(name+'.parquet'))
        manifest[name] = {'rows':len(pd.read_parquet(p,columns=['symbol'])),'source':p.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    p = src/'candles-2026-11.json'
    blocks = json.loads(p.read_text())
    rows = [(b['symbol'],b['day'],*r) for b in blocks for r in b['candles']]
    c = pd.DataFrame(rows, columns=['symbol','day','open_ms','open','high','low','close','quote','taker','count'])
    c['open_ms']=c.open_ms.astype('int64')
    c['count']=c['count'].astype('int64')
    c['available_at']=c.open_ms+900_000
    c=c[c['count']==15].sort_values(['symbol','open_ms']).reset_index(drop=True)
    c.to_parquet(out/'candles.parquet',index=False,compression='zstd')
    manifest['candles']={'rows':len(c),'source':p.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'discarded_partial':len(rows)-len(c)}
    # Source asset_types lists only instruments with eligible outcomes.
    # Catalog keeps all verified archives, even when no trades occurred.
    coverage=pd.read_csv(src/'coverage-2026-11.csv')
    catalog=coverage.loc[coverage.status.eq('verified'),['symbol','rows','zero_trade']].copy()
    exchange=json.loads((src/'exchange_info.json').read_text())
    types={i['symbol']:i.get('underlyingType','unknown') for i in exchange['symbols']}
    catalog['underlying_type']=catalog.symbol.map(types).fillna('unknown')
    eligible=set(pd.read_csv(src/'asset_types.csv').symbol)
    catalog['has_eligible_references']=catalog.symbol.isin(eligible)
    catalog.to_parquet(out/'instrument_catalog.parquet',index=False,compression='zstd')
    manifest['instrument_catalog']={'rows':len(catalog),'source':'coverage-2026-11.csv + exchange_info.json + asset_types.csv','source_sha256':{n:hashlib.sha256((src/n).read_bytes()).hexdigest() for n in ['coverage-2026-11.csv','exchange_info.json','asset_types.csv']}}
    for k in manifest:
        manifest[k]['parquet_sha256']=hashlib.sha256((out/(k+'.parquet')).read_bytes()).hexdigest()
    (out/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
if __name__ == '__main__':
    p=argparse.ArgumentParser();p.add_argument('source',type=Path);p.add_argument('--out', type=Path,default=ROOT/'data');a=p.parse_args();convert(a.source,a.out)
