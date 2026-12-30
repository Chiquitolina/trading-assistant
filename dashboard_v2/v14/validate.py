"""Frozen V1.3 behavior validation, no fitting on forward data."""
import argparse, hashlib, json, math
from pathlib import Path
import numpy as np
import pandas as pd
import duckdb
from v13 import engine as e
from .acquire import MONTHS,DAYS
P=Path(__file__).parent
START='2026-09-02'; SPLIT='2026-10-17'; FWD='2026-12-01'; END='2026-12-29'
def ms(t):return pd.Timestamp(t,tz='UTC').value//10**6
def lit(p):return "'"+str(p).replace("'","''")+"'"
def stage(root,stage_dir,s):
    records=[]
    paths=[]
    for p in MONTHS+DAYS:
        mark=root/'audit'/s/(p+'.json')
        if not mark.exists():raise RuntimeError(f'Missing audit {s} {p}')
        r=json.loads(mark.read_text());records.append(r)
        if r['status'] not in ('verified','absent'):raise RuntimeError(f'Unresolved {s} {p}: {r["status"]}')
        if r['status']=='verified':
            path=root/'raw'/('symbol='+s)/('period='+p)/'data.parquet'
            if hashlib.sha256(path.read_bytes()).hexdigest()!=r['parquet_sha256']:raise RuntimeError(f'Raw mismatch {s} {p}')
            paths.append(path)
    if not paths:return records
    d=pd.concat([pd.read_parquet(p) for p in paths],ignore_index=True).sort_values('time').reset_index(drop=True)
    if d.time.duplicated().any():raise ValueError('Duplicate')
    # V1.3 used September 2 as raw start; exactly reproduce that warmup.
    d=d[d.time>=ms(START)]
    old=e.START,e.SPLIT,e.END
    try:
        e.START,e.SPLIT,e.END=ms(START),ms(SPLIT),ms(END)
        sn=e.causal_snapshots(d,s,'COIN')
        e.END=ms(FWD)
        hist=e.build_symbol(d,s,'COIN')
        e.START,e.SPLIT,e.END=ms(FWD)-1,ms(FWD),ms(END)
        fw=e.build_symbol(d,s,'COIN')
        if not fw.empty:fw['split']='forward'
        labels=pd.concat([hist,fw],ignore_index=True)
    finally:e.START,e.SPLIT,e.END=old
    for c,a in [('snap',sn),('label',labels)]:
        if not a.empty:a.to_parquet(stage_dir/c/(s+'.parquet'),index=False,compression='zstd')
    return records
CONDITIONS={
'ER alta':'er15>=.6','ER baja':'er15<=.2','RVOL >=2':'rvol15>=2','Flow quintil superior':'rank_pct>.8','Flow Top10':'rank<=10',
'Entrada Top10':'new_top10','Persistencia Top10 4':'persist_top10','Taker comprador':'imb15>=.2','Taker vendedor':'imb15<=-.2',
'Aceleración quote60':'accel60>=1.5','Vol alta':'vol15>=.5','Vol baja':'vol15<.2','Breadth alta':'breadth>=.7','Breadth baja':'breadth<=.3',
'BTC alineado':'btc_ret60*ret15>0','BTC opuesto':'btc_ret60*ret15<0'}
def block_ci(a,seed=130719,reps=20000):
    a=np.asarray(a,float);n=len(a)
    if n<5 or a[:,1].sum()==0:return np.nan,np.nan,np.nan
    rng=np.random.default_rng(seed)
    ix=((rng.integers(0,n,(reps,math.ceil(n/3)))[:,:,None]+np.arange(3))%n).reshape(reps,-1)[:,:n]
    m=a[ix].sum(1);v=m[m[:,1]>0,0]/m[m[:,1]>0,1]
    if len(v)<100:return np.nan,np.nan,np.nan
    return *np.quantile(v,[.025,.975]),min(1,2*min((np.sum(v<=0)+1)/(len(v)+1),(np.sum(v>=0)+1)/(len(v)+1)))
def holm(p):
    p=np.asarray(p,float);valid=np.isfinite(p);x=np.where(valid,p,1);ix=np.argsort(x);o=np.empty_like(x);o[ix]=np.minimum(1,np.maximum.accumulate((len(x)-np.arange(len(x)))*x[ix]));o[~valid]=np.nan;return o
def matched(g,keys,endpoint,days):
    t=g[g.treated].set_index(keys);c=g[~g.treated].set_index(keys)
    z=t.join(c,lsuffix='_t',rsuffix='_c',how='inner').reset_index()
    z['delta_sum']=z[endpoint+'_t']-z.n_t*z[endpoint+'_c']/z.n_c
    dd=z.groupby('day')[['delta_sum','n_t']].sum().reindex(days,fill_value=0)
    n=int(z.n_t.sum());nt=int(t.n.sum());lo,hi,p=block_ci(dd)
    return dict(n_treated=nt,n_matched=n,n_control=int(z.n_c.sum()),coverage=n/nt if nt else np.nan,delta=z.delta_sum.sum()/n if n else np.nan,lo=lo,hi=hi,p_boot=p),z
def date_range(split):
    a,b={'explore':(START,SPLIT),'check':(SPLIT,FWD),'forward':(FWD,END)}[split]
    return pd.date_range(a,b,inclusive='left').strftime('%Y-%m-%d')
def aggregate(c,out):
    sums=[];matches=[];within=[];weeks=[];assets=[]
    for name,cond in {'Baseline':'true',**CONDITIONS}.items():
        where='WHERE btc_ret60 IS NOT NULL' if name.startswith('BTC ') else ''
        z=c.execute(f"""SELECT split,horizon,day,vb,rb,coalesce(({cond}),false) treated,count(*) n,sum(range_pct) range_pct,sum(signed_ret) signed_ret,sum(return_pct) return_pct,sum(CAST(continuation AS INTEGER)) continuation,sum(CAST(reversal AS INTEGER)) reversal FROM obs {where} GROUP BY ALL""").df()
        for (split,h),g in z.groupby(['split','horizon']):
            a=g[g.treated];n=int(a.n.sum());sums.append(dict(split=split,horizon=h,condition=name,n=n,**{k:a[k].sum()/n if n else np.nan for k in ['range_pct','signed_ret','return_pct','continuation','reversal']}))
            if name=='Baseline':continue
            for ep in ['range_pct','signed_ret']:
                r,pairs=matched(g,['day','vb','rb'],ep,date_range(split))
                matches.append(dict(split=split,horizon=h,condition=name,endpoint=ep,**r))
                if name=='Flow quintil superior':
                    pairs['week']=((pd.to_datetime(pairs.day)-pd.Timestamp(date_range(split)[0])).dt.days//7)+1
                    for week,q in pairs.groupby('week'):
                        weeks.append(dict(split=split,horizon=h,endpoint=ep,week=int(week),n=int(q.n_t.sum()),delta=q.delta_sum.sum()/q.n_t.sum()))
        if name=='Baseline':continue
        # Additional within-asset robustness for primary Flow only (and both endpoints).
        if name=='Flow quintil superior':
            z=c.execute(f"""SELECT split,horizon,symbol,day,vb,rb,({cond}) treated,count(*) n,sum(range_pct) range_pct,sum(signed_ret) signed_ret FROM obs GROUP BY ALL""").df()
            for (split,h),g in z.groupby(['split','horizon']):
                for ep in ['range_pct','signed_ret']:
                    r,pairs=matched(g,['symbol','day','vb','rb'],ep,date_range(split))
                    q=pairs.groupby('symbol')[['delta_sum','n_t']].sum()
                    q['delta']=q.delta_sum/q.n_t
                    within.append(dict(split=split,horizon=h,condition=name,endpoint=ep,**r,equal_asset_delta=q.delta.mean(),assets=len(q)))
                    for s,row in q.iterrows():assets.append(dict(split=split,horizon=h,endpoint=ep,symbol=s,n=int(row.n_t),delta=row.delta))
        print('condition',name,flush=True)
    pd.DataFrame(sums).to_csv(out/'conditional.csv',index=False)
    m=pd.DataFrame(matches);m['p_holm']=m.groupby('split').p_boot.transform(holm);m.to_csv(out/'matched.csv',index=False)
    for name,data in [('within_asset',within),('weekly',weeks),('assets',assets)]:pd.DataFrame(data).to_csv(out/(name+'.csv'),index=False)
COLS=['ret15','ret60','er15','vol15','vol60','rvol15','imb15','imb60','rank_pct','accel60','ln(1+quote60)','breadth','dispersion','btc_ret60']
def incremental(c,out):
    rows=[];coeff=[]
    for h in (15,60):
        def batches(split):
            cur=c.execute(f"SELECT {','.join(COLS)},range_pct,signed_ret FROM obs WHERE horizon=? AND split=? AND btc_ret60 IS NOT NULL AND dispersion IS NOT NULL",[h,split])
            while True:
                b=cur.fetchmany(65536)
                if not b:break
                z=np.asarray(b,float);z=z[np.isfinite(z).all(1)]
                if len(z):yield z
        n=0;s=np.zeros(16);gram=np.zeros((16,16))
        for z in batches('explore'):n+=len(z);s+=z.sum(0);gram+=z.T@z
        if n<100:raise RuntimeError('Insufficient frozen training')
        mean=s/n;cov=gram-n*np.outer(mean,mean);std=np.sqrt(np.maximum(np.diag(cov)[:14]/n,0));std[std==0]=1
        betas={}
        for name,k in [('price_vol',5),('plus_flow',11),('plus_context',14)]:
            beta=np.linalg.solve(cov[:k,:k]/np.outer(std[:k],std[:k])+100*np.eye(k),cov[:k,14:]/std[:k,None]);betas[name]=(k,beta)
            coeff.append(dict(horizon=h,model=name,features=COLS[:k],mean=mean[:k].tolist(),std=std[:k].tolist(),intercept=mean[14:].tolist(),beta=beta.tolist(),n_train=n))
        for split in ['check','forward']:
            nt=0;err={name:np.zeros((2,2)) for name in betas};base=np.zeros((2,2))
            for z in batches(split):
                nt+=len(z);y=z[:,14:];x=(z[:,:14]-mean[:14])/std;res=y-mean[14:];base[0]+=abs(res).sum(0);base[1]+=(res**2).sum(0)
                for name,(k,beta) in betas.items():
                    r=y-(x[:,:k]@beta+mean[14:]);err[name][0]+=abs(r).sum(0);err[name][1]+=(r**2).sum(0)
            if not nt:raise RuntimeError('Empty evaluation')
            for name,r in err.items():
                for j,ep in enumerate(['range_pct','signed_ret']):
                    rows.append(dict(split=split,horizon=h,endpoint=ep,model=name,n_train=n,n_eval=nt,mae=r[0,j]/nt,mean_baseline_mae=base[0,j]/nt,oos_r2=1-r[1,j]/base[1,j]))
    pd.DataFrame(rows).to_csv(out/'incremental.csv',index=False)
    (out/'frozen_models.json').write_text(json.dumps(coeff,indent=2))
def run(root,out,scope,stage_dir):
    syms=json.loads((P/'universe.json').read_text())[scope]
    # Fail closed before staging a partial panel.
    records=[]
    for s in syms:
        for p in MONTHS+DAYS:
            mark=root/'audit'/s/(p+'.json')
            if not mark.exists() or json.loads(mark.read_text())['status'] not in ('verified','absent'):raise RuntimeError(f'Incomplete {scope}: {s} {p}')
    out.mkdir(parents=True,exist_ok=True)
    for sub in ['snap','label']:
        (stage_dir/sub).mkdir(parents=True,exist_ok=True)
        if any((stage_dir/sub).iterdir()):raise RuntimeError('Use new staging directory')
    for i,s in enumerate(syms):
        records.extend(stage(root,stage_dir,s))
        if i%10==0:print('stage',i+1,len(syms),flush=True)
    audit=pd.DataFrame(records);audit.to_csv(out/'coverage.csv',index=False)
    c=duckdb.connect(':memory:',config={'threads':4,'memory_limit':'1500MB','temp_directory':str(stage_dir/'spill')})
    c.execute(f"CREATE VIEW s AS SELECT * FROM read_parquet({lit(stage_dir/'snap/*.parquet')})")
    ctx="""WITH r AS (
      SELECT *,count(*) OVER w AS panel_n,row_number() OVER (PARTITION BY available_at ORDER BY quote60 DESC,symbol ASC) AS rank,
      (rank() OVER (PARTITION BY available_at ORDER BY quote60 ASC)+(count(*) OVER (PARTITION BY available_at,quote60)-1)/2.0)/count(*) OVER w AS rank_pct,
      avg(CAST(ret60>0 AS INTEGER)) OVER w AS breadth,stddev_samp(ret60) OVER w AS dispersion,
      max(CASE WHEN symbol='BTCUSDT' THEN ret60 END) OVER w AS btc_ret60 FROM s WINDOW w AS (PARTITION BY available_at)
    ), l AS (SELECT *,lag(rank,1) OVER w r1,lag(rank,2) OVER w r2,lag(rank,3) OVER w r3,lag(available_at,1) OVER w t1,lag(available_at,2) OVER w t2,lag(available_at,3) OVER w t3 FROM r WINDOW w AS (PARTITION BY symbol ORDER BY available_at))
    SELECT * EXCLUDE(r1,r2,r3,t1,t2,t3),coalesce(rank<=10 AND r1>10 AND available_at-t1=900000,false) new_top10,coalesce(rank<=10 AND r1<=10 AND r2<=10 AND r3<=10 AND available_at-t1=900000 AND available_at-t2=1800000 AND available_at-t3=2700000,false) persist_top10 FROM l"""
    c.execute(f"CREATE TABLE ctx AS {ctx}")
    c.execute(f"CREATE VIEW lab AS SELECT * FROM read_parquet({lit(stage_dir/'label/*.parquet')})")
    c.execute("""CREATE TABLE obs AS SELECT l.*,x.panel_n,x.rank,x.rank_pct,x.breadth,x.dispersion,x.btc_ret60,x.new_top10,x.persist_top10,CASE WHEN l.vol15<.2 THEN 0 WHEN l.vol15<.5 THEN 1 ELSE 2 END vb,CASE WHEN abs(l.ret15)<.2 THEN 0 WHEN abs(l.ret15)<.5 THEN 1 ELSE 2 END rb FROM lab l JOIN ctx x USING(symbol,available_at)""")
    assert c.execute('SELECT count(*) FROM lab').fetchone()==c.execute('SELECT count(*) FROM obs').fetchone()
    assert c.execute(f"SELECT count(*) FROM obs WHERE label_available_at>CASE split WHEN 'explore' THEN {ms(SPLIT)} WHEN 'check' THEN {ms(FWD)} ELSE {ms(END)} END OR label_available_at<=available_at").fetchone()[0]==0
    aggregate(c,out);incremental(c,out)
    c.execute(f"COPY (SELECT * FROM obs WHERE split='forward') TO {lit(out/'observations')} (FORMAT PARQUET,PARTITION_BY(day,horizon),COMPRESSION ZSTD)")
    c.execute(f"COPY (SELECT * FROM ctx WHERE available_at>={ms(FWD)} AND available_at<{ms(END)}) TO {lit(out/'snapshots.parquet')} (FORMAT PARQUET,COMPRESSION ZSTD)")
    counts=c.execute('SELECT split,horizon,count(*) n,count(DISTINCT symbol) symbols,min(panel_n) min_panel,max(panel_n) max_panel FROM obs GROUP BY ALL ORDER BY ALL').df()
    counts.to_csv(out/'counts.csv',index=False)
    meta=dict(scope=scope,requested_symbols=syms,archive_status=audit.status.value_counts().to_dict(),raw_rows=int(audit.rows.sum()),protocol_sha256=hashlib.sha256((P/'PROTOCOL.md').read_bytes()).hexdigest(),forward=[FWD,END],engine_sha256=hashlib.sha256(Path(e.__file__).read_bytes()).hexdigest(),counts=counts.to_dict('records'))
    (out/'summary.json').write_text(json.dumps(meta,indent=2));c.close();print(json.dumps(meta),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--stage',type=Path,required=True);p.add_argument('--scope',choices=['panel','fallback','full'],default='panel');a=p.parse_args();run(a.root,a.out,a.scope,a.stage)
