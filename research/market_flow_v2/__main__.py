"""Reproducible cross-sectional scanner and event study."""
from urllib.parse import quote
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import json
import re
from urllib.request import urlopen
import zipfile
import pandas as pd
import numpy as np
from .features import build
from .diagnostics import diagnostics
from .study import study
from .oi import enrich
from .lux import evaluate


def read(path):
    d = pd.read_csv(path)
    if d.empty or not d.close_time.eq(d.open_time+299999).all():
        raise ValueError(str(path))
    d['ts'] = pd.to_datetime(d.open_time+300000, unit='ms', utc=True)
    d = d.rename(columns={'quote_volume':'quote','taker_buy_quote_volume':'buy','count':'trades'})
    return d[['ts','open','high','low','close','quote','buy','trades']].assign(symbol=path.name.split('-')[0])


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--months',nargs='+',default=['2026-11'])
    ap.add_argument('--universe',type=Path,default=Path('refs/market_intelligence_v1_symbols.txt'))
    ap.add_argument('--cache',type=Path,default=Path('reports/market_flow_v2_cache'))
    ap.add_argument('--out',type=Path,default=Path('reports/market_flow_v2'))
    ap.add_argument('--oi-days',nargs='+',help='UTC YYYY-MM-DD, include previous day for warm-up')
    ap.add_argument('--oi-cache',type=Path,default=Path('reports/market_flow_v2_oi'))
    ap.add_argument('--lux',type=Path)
    ap.add_argument('--offline',action='store_true')
    ap.add_argument('--export-panel',action='store_true')
    args=ap.parse_args()
    symbols=sorted(set(args.universe.read_text().split()))
    args.out.mkdir(parents=True,exist_ok=True)
    args.cache.mkdir(parents=True,exist_ok=True)
    if not all(re.fullmatch(r'[\w]+USDT',s) for s in symbols) or not all(re.fullmatch(r'\d{4}-\d\d',m) for m in args.months):
        ap.error('Revisar símbolos y meses')
    def download(key):
        s,m=key
        path=args.cache/f'{s}-5m-{m}.zip'
        url=f'https://data.binance.vision/data/futures/um/monthly/klines/{quote(s)}/5m/{quote(path.name)}'
        if not path.exists() and not args.offline:
            with urlopen(url,timeout=60) as f:
                payload=f.read()
            with urlopen(url+'.CHECKSUM',timeout=60) as f:
                if hashlib.sha256(payload).hexdigest()!=f.read().decode().split()[0]:
                    raise ValueError(path.name)
            path.write_bytes(payload)
        with zipfile.ZipFile(path) as z:
            if z.testzip() is not None:
                raise ValueError(path.name)
        return path
    with ThreadPoolExecutor(8) as pool:
        paths=list(pool.map(download,[(s,m) for s in symbols for m in args.months]))
    (args.out/'sha256.txt').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name+'\n' for p in paths))
    bars=pd.concat(map(read,paths),ignore_index=True)
    bars['oi']=np.nan
    if args.oi_days:
        days=pd.to_datetime(args.oi_days,utc=True)
        t=bars.ts.dt.normalize()
        take=(t.isin(days) & ((bars.ts.dt.hour>0)|(bars.ts.dt.minute>=15)|(t-pd.Timedelta(days=1)).isin(days)))
        if args.offline:
            for day in days:
                for sym in symbols:
                    file=args.oi_cache/f'{sym}-metrics-{day:%Y-%m-%d}.zip'
                    if not file.exists():
                        raise FileNotFoundError(file)
        def join(g):
            return enrich(g,args.oi_cache).oi
        with ThreadPoolExecutor(10) as pool:
            bars.loc[take,'oi']=pd.concat(pool.map(join,[g for _,g in bars[take].groupby('symbol')]))
    print('Datos',len(bars),bars.symbol.nunique(),flush=True)
    p=build(bars,min_symbols=max(2,int(np.ceil(.95*len(symbols)))))
    del bars
    print('Panel',len(p),flush=True)
    p[p.ts>p.ts.max()-pd.Timedelta(hours=3)].to_csv(args.out/'latest.csv',index=False)
    if args.export_panel:
        p.to_csv(args.out/'panel.csv.gz',index=False,compression={'method':'gzip','compresslevel':1})
    # Hold rank fixed until the full baseline can be evaluated.
    p.loc[p.rvol_4h.isna(),'rank_flow']=np.nan
    audit=dict(rows=len(p),symbols=len(symbols),start=str(p.ts.min()),end=str(p.ts.max()),
               obs=int(p.rank_flow.notna().sum()),oi_change=int(p.oi_change.notna().sum()),
               gaps=int((p.groupby('symbol',observed=True).ts.diff()>pd.Timedelta(minutes=5)).sum()))
    (args.out/'coverage.json').write_text(json.dumps(audit,indent=2))
    p.groupby('symbol',observed=True).agg(first=('ts','min'),last=('ts','max'),bars=('ts','size'),
        ranks=('rank_flow','count'),oi=('oi_change','count')).to_csv(args.out/'universe.csv')
    if not args.lux:
        (args.out/'lux.csv').unlink(missing_ok=True)
    if args.lux:
        evaluate(p,args.lux,top_n=10).to_csv(args.out/'lux.csv',index=False)
    diagnostics(p,args.out)
    study(p,args.lux).to_csv(args.out/'summary.csv',index=False)
    print(audit)


if __name__=='__main__':
    main()
