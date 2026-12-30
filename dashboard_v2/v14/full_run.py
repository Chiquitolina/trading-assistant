"""Execute frozen V1.4.0, then decompose by panel membership using census context."""
from .validate import *
from .stage_full import U
from .census import rebuild
from .scores import score
import sys
def build(stage_dir,cache):
    cache.mkdir(exist_ok=True,parents=True)
    c=duckdb.connect(config={'threads':4,'memory_limit':'2150MB','temp_directory':str(cache/'spill'),'preserve_insertion_order':False})
    c.execute(f"CREATE VIEW snaps AS SELECT * FROM read_parquet({lit(stage_dir/'snap/*.parquet')})")
    c.execute(f"CREATE VIEW labels AS SELECT * FROM read_parquet({lit(stage_dir/'label/*.parquet')})")
    ctx="""WITH r AS (
      SELECT *,count(*) OVER w AS panel_n,row_number() OVER (PARTITION BY available_at ORDER BY quote60 DESC,symbol ASC) AS rank,
      (rank() OVER (PARTITION BY available_at ORDER BY quote60 ASC)+(count(*) OVER (PARTITION BY available_at,quote60)-1)/2.0)/count(*) OVER w AS rank_pct,
      avg(CAST(ret60>0 AS INTEGER)) OVER w AS breadth,stddev_samp(ret60) OVER w AS dispersion,
      max(CASE WHEN symbol='BTCUSDT' THEN ret60 END) OVER w AS btc_ret60 FROM s WINDOW w AS (PARTITION BY available_at)
    ), l AS (SELECT *,lag(rank,1) OVER w r1,lag(rank,2) OVER w r2,lag(rank,3) OVER w r3,lag(available_at,1) OVER w t1,lag(available_at,2) OVER w t2,lag(available_at,3) OVER w t3 FROM r WINDOW w AS (PARTITION BY symbol ORDER BY available_at))
    SELECT * EXCLUDE(r1,r2,r3,t1,t2,t3),coalesce(rank<=10 AND r1>10 AND available_at-t1=900000,false) new_top10,coalesce(rank<=10 AND r1<=10 AND r2<=10 AND r3<=10 AND available_at-t1=900000 AND available_at-t2=1800000 AND available_at-t3=2700000,false) persist_top10 FROM l"""
    # Materialize separate time slabs with a 45-minute lookback for lag(3).
    for i,lo in enumerate(range(ms(START),ms(END),86400000*10)):
        hi=min(lo+864000000,ms(END))
        target=cache/f'obs{i}.parquet'
        print('slab',i,flush=True)
        c.execute(f"CREATE OR REPLACE VIEW s AS SELECT * FROM snaps WHERE available_at >= {lo-2700000} AND available_at < {hi}")
        c.execute(f"CREATE OR REPLACE TABLE ctx AS SELECT * FROM ({ctx}) WHERE available_at >= {lo}")
        c.execute(f"CREATE OR REPLACE VIEW lab AS SELECT * FROM labels WHERE available_at >= {lo} AND available_at < {hi}")
        c.execute("""CREATE OR REPLACE TABLE obs AS SELECT l.*,x.panel_n,x.rank,x.rank_pct,x.breadth,x.dispersion,x.btc_ret60,x.new_top10,x.persist_top10,CASE WHEN l.vol15<.2 THEN 0 WHEN l.vol15<.5 THEN 1 ELSE 2 END vb,CASE WHEN abs(l.ret15)<.2 THEN 0 WHEN abs(l.ret15)<.5 THEN 1 ELSE 2 END rb FROM lab l JOIN ctx x USING(symbol,available_at)""")
        assert c.execute('SELECT count(*) FROM lab').fetchone()==c.execute('SELECT count(*) FROM obs').fetchone()
        assert c.execute(f"SELECT count(*) FROM obs WHERE label_available_at>CASE split WHEN 'explore' THEN {ms(SPLIT)} WHEN 'check' THEN {ms(FWD)} ELSE {ms(END)} END OR label_available_at<=available_at").fetchone()[0]==0
        c.execute(f"COPY (SELECT * FROM obs ORDER BY split,horizon,symbol,available_at) TO {lit(target)} (FORMAT PARQUET,COMPRESSION ZSTD)")
        if hi>ms(FWD):
            c.execute(f"COPY (SELECT * FROM ctx WHERE available_at>={ms(FWD)} ORDER BY symbol,available_at) TO {lit(cache/f'sn{i}.parquet')} (FORMAT PARQUET,COMPRESSION ZSTD)")
    c.close()

def analyze(stage_dir,cache,dest,build_cache=True):
    rebuild()
    records=[];stats=[]
    for s in U['full']:
        row,files=json.loads((stage_dir/'meta'/(s+'.json')).read_text())
        if row['symbol']!=s or [x['period'] for x in files]!=MONTHS+DAYS:raise ValueError(s)
        stats.append(row);records.extend(files)
    if len(records)!=528*31:raise ValueError('Incomplete census')
    if build_cache:build(stage_dir,cache)
    dest.mkdir(exist_ok=True,parents=True)
    instruments=pd.DataFrame(stats)
    instruments.loc[(instruments.forward_15==0)&(instruments.dec_minutes>0)&(instruments.dec_minutes==instruments.zero_trade_dec),'reason']='zero trades in all available December minutes'
    instruments['panel']=instruments.symbol.isin(U['panel'])
    instruments['missing_dec_minutes']=40320-instruments.dec_minutes
    instruments.to_csv(dest/'instrument_audit.csv',index=False)
    c=duckdb.connect(config={'threads':4,'memory_limit':'1800MB','temp_directory':str(cache/'spill'),'preserve_insertion_order':False})
    c.execute(f"CREATE VIEW population AS SELECT * FROM read_parquet({lit(cache/'obs*.parquet')})")
    daily=c.sql("""SELECT day,symbol,horizon,count(*) n,min(available_at) first_ms,max(available_at) last_ms,
            count(*) FILTER (WHERE rank_pct>.8) top_n,avg(range_pct) mean_range,avg(signed_ret) mean_signed,
            avg(range_pct) FILTER (WHERE rank_pct>.8) top_range
            FROM population WHERE split='forward' GROUP BY ALL ORDER BY day,symbol,horizon""").df()
    daily.to_parquet(dest/'instrument_days.parquet',index=False,compression='zstd')
    panel="symbol IN ("+','.join(map(lit,U['panel']))+")"
    for scope,subset in [('full','true'),('rest','NOT '+panel),('panel_full',panel)]:
        out=dest.parent/scope
        out.mkdir(exist_ok=True,parents=True)
        syms=[s for s in U['full'] if scope=='full' or (s in U['panel'])==(scope=='panel_full')]
        audit=pd.DataFrame(records);audit=audit[audit.symbol.isin(syms)]
        audit.to_csv(out/'coverage.csv',index=False)
        # Same training for all breakdowns. Holdouts evaluated strictly within group.
        c.execute(f"CREATE OR REPLACE VIEW obs AS SELECT * FROM population WHERE {subset}")
        print('analysis',scope,flush=True)
        aggregate(c,out)
        if scope=='full':incremental(c,out)
        else:score(c,dest,out)
        if scope=='full':
            c.execute(f"COPY (SELECT * FROM obs WHERE split='forward') TO {lit(out/'observations')} (FORMAT PARQUET,PARTITION_BY(day,horizon),COMPRESSION ZSTD)")
            c.execute(f"COPY (SELECT * FROM read_parquet({lit(cache/'sn*.parquet')}) ORDER BY symbol,available_at) TO {lit(out/'snapshots.parquet')} (FORMAT PARQUET,COMPRESSION ZSTD)")
        counts=c.execute('SELECT split,horizon,count(*) n,count(DISTINCT symbol) symbols,min(panel_n) min_panel,max(panel_n) max_panel FROM obs GROUP BY ALL ORDER BY ALL').df()
        counts.to_csv(out/'counts.csv',index=False)
        meta=dict(scope=scope,requested_symbols=syms,archive_status=audit.status.value_counts().to_dict(),raw_rows=int(audit.rows.sum()),protocol_sha256=hashlib.sha256((P/'PROTOCOL.md').read_bytes()).hexdigest(),forward=[FWD,END],engine_sha256=hashlib.sha256(Path(e.__file__).read_bytes()).hexdigest(),counts=counts.to_dict('records'))
        (out/'summary.json').write_text(json.dumps(meta,indent=2))
    c.close()
if __name__=='__main__':
    analyze(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]),'--reuse-cache' not in sys.argv)
