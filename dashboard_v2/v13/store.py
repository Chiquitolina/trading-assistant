"""Read-only, parameterized DuckDB querying, isolated from Foundation."""
import os, json
from pathlib import Path
import duckdb
import pandas as pd
ROOT=Path(__file__).resolve().parent
def result_root():return Path(os.environ.get('QUANT_V13_RESULTS',str(ROOT/'results')))
def raw_root():return Path(os.environ.get('QUANT_V13_RAW',str(ROOT/'raw')))
def metadata():
    p=result_root()/'summary.json'
    return json.loads(p.read_text()) if p.exists() else None
def csv(name):
    if name not in ('conditional','matched','incremental','coverage'):raise ValueError('Unknown dataset')
    return pd.read_csv(result_root()/(name+'.csv'))
def query(sql,params):
    with duckdb.connect(':memory:',config={'threads':2,'memory_limit':'512MB'}) as c:
        return c.execute(sql,params).df()
def observation_path():
    return str(result_root()/'observations.parquet') if (result_root()/'observations.parquet').exists() else str(result_root()/'observations'/'**'/'*.parquet')
def snapshot_path():
    return str(result_root()/'snapshots.parquet') if (result_root()/'snapshots.parquet').exists() else str(result_root()/'snapshots'/'**'/'*.parquet')
# Only fixed, reviewed condition definitions. No arbitrary SQL.
CONDITION_SQL={
 'Baseline':'TRUE','ER alta':'er15>=0.6','ER baja':'er15<=0.2','RVOL >=2':'rvol15>=2',
 'Flow quintil superior':'rank_pct>0.8','Flow Top10':'rank<=10','Entrada Top10':'new_top10',
 'Persistencia Top10 4':'persist_top10','Taker comprador':'imb15>=0.2','Taker vendedor':'imb15<=-0.2',
 'Aceleración quote60':'accel60>=1.5','Vol alta':'vol15>=0.5','Vol baja':'vol15<0.2',
 'Breadth alta':'breadth>=0.7','Breadth baja':'breadth<=0.3','BTC alineado':'btc_ret60*ret15>0','BTC opuesto':'btc_ret60*ret15<0'}
def explore(split,horizon,conditions,symbol=None):
    if split not in ('explore','check') or horizon not in (15,60):raise ValueError('Invalid split or horizon')
    if any(x not in CONDITION_SQL for x in conditions):raise ValueError('Unknown condition')
    where=' AND '.join('('+CONDITION_SQL[x]+')' for x in conditions) or 'TRUE'
    extra=' AND symbol=?' if symbol else ''
    params=[observation_path(),split,horizon]+([symbol] if symbol else [])
    return query(f"""SELECT day,count(*) n,avg(range_pct) range_pct,avg(signed_ret) signed_ret,
      avg(return_pct) return_pct,avg(up_pct) up_pct,avg(down_pct) down_pct,
      avg(CAST(continuation AS INTEGER)) continuation,avg(CAST(reversal AS INTEGER)) reversal
      FROM read_parquet(?) WHERE type='COIN' AND split=? AND horizon=?{extra} AND {where}
      GROUP BY day ORDER BY day""",params)
def candles(symbol,day,cutoff):
    # Fixed symbol catalogue and month/day validation prevent path injection.
    meta=metadata()
    if not meta or symbol not in meta['symbols']:raise ValueError('Unknown symbol')
    start=int(pd.Timestamp(day,tz='UTC').timestamp()*1000)
    if not start<=cutoff<=start+86400000:raise ValueError('Invalid cutoff')
    p=raw_root()/('symbol='+symbol)/('month='+day[:7])/'data.parquet'
    if not p.exists():return pd.DataFrame()
    return query('SELECT time, time+60000 AS available_at, open,high,low,close,quote,trades FROM read_parquet(?) WHERE time>=? AND time+60000<=? ORDER BY time',[str(p),start,int(cutoff)])
def replay_context(cutoff,kind='COIN'):
    return query("SELECT symbol,available_at,ret15,ret60,quote60,rank,rank_pct,breadth,dispersion,panel_n,imb60 FROM read_parquet(?) WHERE available_at=? AND type=? ORDER BY rank",[snapshot_path(),int(cutoff),kind])

def compact_available():
    return (ROOT/'full_results'/'compact').exists() and (ROOT/'full_results'/'summary.json').exists()

def explore_compact(split,horizon,conditions,symbol=None):
    if split not in ('explore','check') or horizon not in (15,60):raise ValueError('Invalid split or horizon')
    names=[x for x in CONDITION_SQL if x!='Baseline']
    if any(x not in CONDITION_SQL for x in conditions):raise ValueError('Unknown condition')
    mask=sum(1<<names.index(x) for x in set(conditions) if x!='Baseline')
    extra=' AND symbol=?' if symbol else ''
    params=[str(ROOT/'full_results'/'compact'/'**'/'*.parquet'),split,horizon,mask,mask]+([symbol] if symbol else [])
    return query(f"""SELECT day,count(*) n,avg(range_pct) range_pct,avg(signed_ret) signed_ret,
      avg(return_pct) return_pct,avg(up_pct) up_pct,avg(down_pct) down_pct,
      avg(CAST(continuation AS INTEGER)) continuation,avg(CAST(reversal AS INTEGER)) reversal
      FROM read_parquet(?,hive_partitioning=true) WHERE split=? AND horizon=? AND (condition_mask & ?) = ?{extra}
      GROUP BY day ORDER BY day""",params)
