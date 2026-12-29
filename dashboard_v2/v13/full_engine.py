"""Disk-backed full universe runner. Uses DuckDB to keep memory bounded.
Run only after all candidate statuses resolved; no final labels in context.
"""
import argparse,json,hashlib
from pathlib import Path
import numpy as np,pandas as pd,duckdb
from .engine import load_symbol,causal_snapshots,build_symbol
from .research import select,block_ci,holm
from .store import CONDITION_SQL

def lit(p):return "'"+str(p).replace("'","''")+"'"
def copy(con,sql,path):
    con.execute(f"COPY ({sql}) TO {lit(path)} (FORMAT PARQUET, COMPRESSION ZSTD)")
def execute(root,out,scratch):
    u,a,syms=select(root,'full') # fail closed on incomplete census
    if not syms:raise RuntimeError('No verified assets')
    out.mkdir(parents=True,exist_ok=True);scratch.mkdir(parents=True,exist_ok=True)
    sdir=scratch/'snap';ldir=scratch/'label';sdir.mkdir(exist_ok=True);ldir.mkdir(exist_ok=True)
    from .stage import stage_symbol
    for i,s in enumerate(syms):
        if not stage_symbol(root,scratch,s,u['types'].get(s,'unknown')):raise RuntimeError('Stage not verified: '+s)
        if i%25==0:print('features',i+1,len(syms),flush=True)
    c=duckdb.connect(':memory:',config={'threads':4,'memory_limit':'768MB','temp_directory':str(scratch/'spill')})
    c.execute(f"CREATE VIEW s AS SELECT * FROM read_parquet({lit(sdir/'*.parquet')})")
    ctx="""WITH r AS (
      SELECT *,count(*) OVER w AS panel_n,
      row_number() OVER (PARTITION BY type,available_at ORDER BY quote60 DESC,symbol ASC) AS rank,
      (rank() OVER (PARTITION BY type,available_at ORDER BY quote60 ASC)+(count(*) OVER (PARTITION BY type,available_at,quote60)-1)/2.0)/count(*) OVER w AS rank_pct,
      avg(CAST(ret60>0 AS INTEGER)) OVER w AS breadth,stddev_samp(ret60) OVER w AS dispersion,
      max(CASE WHEN symbol='BTCUSDT' THEN ret60 END) OVER w AS btc_ret60
      FROM s WINDOW w AS (PARTITION BY type,available_at)
    ), lagged AS (
      SELECT *, lag(rank,1) OVER w AS r1,lag(rank,2) OVER w AS r2,lag(rank,3) OVER w AS r3,
      lag(available_at,1) OVER w AS t1,lag(available_at,2) OVER w AS t2,lag(available_at,3) OVER w AS t3
      FROM r WINDOW w AS (PARTITION BY symbol ORDER BY available_at)
    ) SELECT * EXCLUDE(r1,r2,r3,t1,t2,t3),
      coalesce(rank<=10 AND r1>10 AND available_at-t1=900000,false) AS new_top10,
      coalesce(rank<=10 AND r1<=10 AND r2<=10 AND r3<=10 AND available_at-t1=900000 AND available_at-t2=1800000 AND available_at-t3=2700000,false) AS persist_top10
      FROM lagged"""
    copy(c,ctx,out/'snapshots.parquet')
    c.execute(f"CREATE VIEW ctx AS SELECT * FROM read_parquet({lit(out/'snapshots.parquet')})")
    c.execute(f"CREATE VIEW lab AS SELECT * FROM read_parquet({lit(ldir/'*.parquet')})")
    copy(c,"""SELECT l.*,x.panel_n,x.rank,x.rank_pct,x.breadth,x.dispersion,x.btc_ret60,x.new_top10,x.persist_top10
      FROM lab l JOIN ctx x USING(symbol,available_at)""",out/'observations.parquet')
    c.execute(f"CREATE VIEW obs AS SELECT *, CASE WHEN vol15<.2 THEN 0 WHEN vol15<.5 THEN 1 ELSE 2 END AS vb, CASE WHEN abs(ret15)<.2 THEN 0 WHEN abs(ret15)<.5 THEN 1 ELSE 2 END AS rb FROM read_parquet({lit(out/'observations.parquet')}) WHERE type='COIN'")
    # A single scan per pre-registered condition; summary and controls aggregate at day/bin level.
    summaries=[];matched=[]
    for name,condition in CONDITION_SQL.items():
        cond=f'coalesce(({condition}),false)'
        where='WHERE btc_ret60 IS NOT NULL' if name.startswith('BTC ') else ''
        sql=f"""SELECT split,horizon,day,vb,rb,{cond} AS treated,count(*) n,
            sum(range_pct) range_pct,sum(signed_ret) signed_ret,sum(return_pct) return_pct,
            sum(up_pct) up_pct,sum(down_pct) down_pct,sum(CAST(continuation AS INTEGER)) continuation,
            sum(CAST(reversal AS INTEGER)) reversal FROM obs {where} GROUP BY ALL"""
        z=c.execute(sql).df()
        metrics=['range_pct','signed_ret','return_pct','up_pct','down_pct','continuation','reversal']
        for (split,h),g in z.groupby(['split','horizon']):
            t=g[g.treated];nt=int(t.n.sum())
            summaries.append(dict(split=split,horizon=h,condition=name,n=nt,**{k:t[k].sum()/nt if nt else np.nan for k in metrics}))
            if name=='Baseline':continue
            control=g[~g.treated];keys=['day','vb','rb']
            pairs=t.set_index(keys).join(control.set_index(keys),lsuffix='_t',rsuffix='_c',how='inner')
            days=pd.date_range('2026-09-02' if split=='explore' else '2026-10-17','2026-10-16' if split=='explore' else '2026-11-30').strftime('%Y-%m-%d')
            for endpoint in ['range_pct','signed_ret']:
                p=pairs.copy();p['difference_sum']=p[endpoint+'_t']-p.n_t*p[endpoint+'_c']/p.n_c
                dd=p.groupby('day')[['difference_sum','n_t']].sum().reindex(days,fill_value=0)
                n=int(p.n_t.sum());lo,hi,pv=block_ci(dd)
                matched.append(dict(split=split,horizon=h,condition=name,endpoint=endpoint,n_treated=nt,n_matched=n,n_control=int(p.n_c.sum()),coverage=n/nt if nt else np.nan,delta=p.difference_sum.sum()/n if n else np.nan,lo=lo,hi=hi,p_boot=pv))
        print('condition',name,flush=True)
    pd.DataFrame(summaries).to_csv(out/'conditional.csv',index=False)
    mm=pd.DataFrame(matched);mm['p_holm']=mm.groupby('split').p_boot.transform(holm);mm.to_csv(out/'matched.csv',index=False)
    incremental(c).to_csv(out/'incremental.csv',index=False)
    a.to_csv(out/'coverage.csv',index=False);a.to_csv(out/'study_coverage.csv',index=False)
    counts=c.execute("SELECT count(*) n,count(DISTINCT symbol) symbols FROM obs").fetchone()
    types=dict(c.execute(f"SELECT type,count(DISTINCT symbol) FROM read_parquet({lit(out/'observations.parquet')}) GROUP BY type").fetchall())
    meta=dict(scope='full',symbols=syms,eligible_symbols=[r[0] for r in c.execute("SELECT DISTINCT symbol FROM lab ORDER BY symbol").fetchall()],coin_symbols=[r[0] for r in c.execute('SELECT DISTINCT symbol FROM obs ORDER BY symbol').fetchall()],candidate_count=len(u['candidates']),pilot_expected=u['pilot'],verified_partitions=int(a.status.eq('verified').sum()),status_counts=a.status.value_counts().to_dict(),raw_retained_rows=int(a.retained_rows.sum()),coin_observations=counts[0],rows=c.execute('SELECT count(*) FROM lab').fetchone()[0],unique_snapshots=c.execute('SELECT count(*) FROM ctx').fetchone()[0],first='2026-09-02',last='2026-11-30',split='2026-10-17',types=types,protocol_sha256=hashlib.sha256((Path(__file__).parent/'PROTOCOL.md').read_bytes()).hexdigest())
    (out/'summary.json').write_text(json.dumps(meta,indent=2));print(meta,flush=True);c.close()

def incremental(c):
    """Ridge via streaming sufficient statistics, same alpha/scaling as sklearn."""
    cols=['ret15','ret60','er15','vol15','vol60','rvol15','imb15','imb60','rank_pct','accel60','ln(1+quote60) AS logquote','breadth','dispersion','btc_ret60']
    nfeat=len(cols);limits={'price_vol':5,'plus_flow':11,'plus_context':14}
    out=[]
    for h in (15,60):
      selection=f"SELECT {','.join(cols)}, range_pct,signed_ret FROM obs WHERE horizon={h} AND split=? AND btc_ret60 IS NOT NULL AND dispersion IS NOT NULL"
      def batches(split):
        r=c.execute(selection,[split])
        while True:
            b=r.fetchmany(65536)
            if not b:break
            z=np.asarray(b,dtype=float);z=z[np.isfinite(z).all(axis=1)]
            if len(z):yield z
      n=0;s=np.zeros(nfeat+2);gram=np.zeros((nfeat+2,nfeat+2))
      for z in batches('explore'):n+=len(z);s+=z.sum(0);gram+=z.T@z
      if n<100:continue
      mean=s/n;cov=gram-n*np.outer(mean,mean);std=np.sqrt(np.maximum(np.diag(cov)[:nfeat]/n,0));std[std==0]=1
      models={}
      for name,k in limits.items():
        xx=cov[:k,:k]/np.outer(std[:k],std[:k]);xy=cov[:k,nfeat:]/std[:k,None]
        models[name]=(k,np.linalg.solve(xx+100*np.eye(k),xy))
      err={k:np.zeros((2,2)) for k in models};base=np.zeros((2,2));nt=0
      for z in batches('check'):
        nt+=len(z);y=z[:,nfeat:];x=(z[:,:nfeat]-mean[:nfeat])/std
        res=y-mean[nfeat:];base[0]+=np.abs(res).sum(0);base[1]+=(res**2).sum(0)
        for name,(k,beta) in models.items():
            e=y-(x[:,:k]@beta+mean[nfeat:]);err[name][0]+=np.abs(e).sum(0);err[name][1]+=(e**2).sum(0)
      if nt:
        for name,e in err.items():
          for j,ep in enumerate(['range_pct','signed_ret']):
            out.append(dict(horizon=h,endpoint=ep,model=name,n_train=n,n_check=nt,mae=e[0,j]/nt,mean_baseline_mae=base[0,j]/nt,oos_r2=1-e[1,j]/base[1,j]))
    return pd.DataFrame(out)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--scratch',type=Path,required=True);a=p.parse_args();execute(a.root,a.out,a.scratch)
