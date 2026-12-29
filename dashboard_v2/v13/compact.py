"""Export full COIN Explorer dataset with preregistered condition bitmask.
No new computation of features; preserve labels and availability timestamps.
"""
import argparse,json
from pathlib import Path
import duckdb
from .store import CONDITION_SQL
def main():
 p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 if a.out.exists():raise ValueError('Use new destination')
 names=[x for x in CONDITION_SQL if x!='Baseline']
 mask=' + '.join(f"(CAST(coalesce(({CONDITION_SQL[k]}),false) AS BIGINT)*{1<<i})" for i,k in enumerate(names))
 def lit(s):return "'"+str(s).replace("'","''")+"'"
 with duckdb.connect(':memory:',config={'threads':4,'memory_limit':'768MB'}) as c:
  c.execute(f"""COPY (SELECT symbol,available_at,label_available_at,day,split,horizon,range_pct,signed_ret,return_pct,up_pct,down_pct,continuation,reversal,CAST({mask} AS USMALLINT) condition_mask FROM read_parquet({lit(a.source/'observations.parquet')}) WHERE type='COIN') TO {lit(a.out)} (FORMAT PARQUET,COMPRESSION ZSTD,PARTITION_BY(split,horizon,day),OVERWRITE_OR_IGNORE)""")
 (a.out.parent/'condition_mask.json').write_text(json.dumps({k:1<<i for i,k in enumerate(names)},ensure_ascii=False,indent=2))
if __name__=='__main__':main()
