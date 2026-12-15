"""Read-only gap inventory by default; explicit incremental download into a new directory.
Reuses V3.3.3 downloader from crypto-botardo, never modifies source cache.
"""
import argparse,json,os
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_micro_v1 as v

def atomic_json(p,obj):
    t=p.with_suffix(p.suffix+'.tmp');t.write_text(json.dumps(obj,indent=2),encoding='utf8');os.replace(t,p)
def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--npz',action='append',required=True);ap.add_argument('--start',required=True);ap.add_argument('--end',required=True);ap.add_argument('--out');ap.add_argument('--download',action='store_true');ap.add_argument('--max-missing-minutes',type=int,default=1440);a=ap.parse_args()
    lo,hi=v.ms(a.start),v.ms(a.end)
    if lo>=hi or lo%v.MIN or hi%v.MIN:raise ValueError('Unaligned interval')
    frames=[];sources=[]
    for p in a.npz:b,m=v.load_npz(p);frames.append(b);sources.append(m)
    b=v.merge(frames);missing=v.gaps(b,lo,hi);n=sum((z-y)//v.MIN for y,z in missing);plan=dict(symbol='BTCUSDT',start_ms=lo,end_ms=hi,required=(hi-lo)//v.MIN,reused=(hi-lo)//v.MIN-n,missing=n,minimum_rest_pages=sum((z-y+1000*v.MIN-1)//(1000*v.MIN) for y,z in missing),gaps=missing,sources=sources)
    print(json.dumps(plan,indent=2),flush=True)
    if not a.download:return
    if not a.out or n>a.max_missing_minutes:raise ValueError('Specify a new output directory and adequate explicit minute budget')
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True);pp=out/'download_plan.json'
    if pp.exists() and json.loads(pp.read_text())!=json.loads(json.dumps(plan)):raise ValueError('Different checkpoint plan')
    if not pp.exists() and any(out.iterdir()):raise ValueError('Nonempty unrelated output')
    atomic_json(pp,plan)
    from engine.live.data.quant_features_lux_horizontal_v33 import download_minute
    for y,z in missing:
        p=out/f'gap_{y}_{z}.csv.gz';meta=p.with_suffix('.json')
        if p.exists() or meta.exists():
            if not (p.exists() and meta.exists()) or json.loads(meta.read_text())['sha256']!=v.sha(p):raise ValueError('Incomplete/conflicting gap checkpoint: '+str(p))
            x=v.validate(pd.read_csv(p,float_precision='round_trip'))
        else:
            x=v.validate(download_minute('BTCUSDT',y,z))
            if x.close_ms.tolist()!=list(range(y+v.MIN,z+v.MIN,v.MIN)):raise ValueError('Missing fetched minutes')
            tmp=p.with_suffix('.tmp.gz');x.to_csv(tmp,index=False,compression='gzip');os.replace(tmp,p);atomic_json(meta,dict(sha256=v.sha(p),source='BINANCE_USDM_REST_V33'))
        if x.close_ms.tolist()!=list(range(y+v.MIN,z+v.MIN,v.MIN)):raise ValueError('Invalid checkpoint coverage')
        frames.append(x)
    b=v.merge(frames);b=b[b.close_ms.between(lo+v.MIN,hi)];assert not v.gaps(b,lo,hi)
    p=out/'BTCUSDT.npz';mp=p.with_suffix('.json')
    if p.exists() or mp.exists():
        if not(p.exists() and mp.exists()):raise ValueError('Incomplete final output')
        old,_=v.load_npz(p);pd.testing.assert_frame_equal(old.reset_index(drop=True),b.reset_index(drop=True));return
    arr=np.column_stack([b[v.COLS[1:]].to_numpy(),np.full(len(b),np.nan)]);tmp=out/'BTCUSDT.tmp.npz';np.savez_compressed(tmp,values=arr,origin_ms=np.int64(lo));os.replace(tmp,p);atomic_json(mp,dict(symbol='BTCUSDT',sha256=v.sha(p),source='MERGED_VERIFIED_NPZ_AND_REST_V33',plan=plan))
if __name__=='__main__':main()
