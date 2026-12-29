import pandas as pd,numpy as np,pathlib as P
R=P.Path(__file__).resolve().parent/'results'
flow=pd.read_parquet(R/'flow15-2026-11.parquet').rename(columns={'time':'available_at'})
p=pd.read_parquet(R/'sample_paths.parquet');p=p[p.barrier_type=='fixed_0.2'].drop(columns=['barrier_type'])
x=p.merge(flow,on=['symbol','available_at'],how='inner',validate='many_to_one')
btc=flow[flow.symbol=='BTCUSDT'][['available_at','ret60']].rename(columns={'ret60':'btc_ret60'})
x=x.merge(btc,on='available_at',how='left',validate='many_to_one')
x['range']=x.up-x.down;x['signed']=np.sign(x.ret15)*x.ret;x['cont']=x.ret15*x.ret>0
m={'all':np.ones(len(x),bool),'top_quote_20pct':x.rank_quote_pct>.8,'other_quote':x.rank_quote_pct<=.8,'breadth_ge_70pct':x.breadth>=.7,'breadth_le_30pct':x.breadth<=.3,'btc_aligned':x.btc_ret60*x.ret15>0,'btc_opposed':x.btc_ret60*x.ret15<0}
# diagnosis: fixed buckets by observed vol15; no thresholds learned from future outcomes
rows=[]
for name,mask in m.items():
 for vb,vm in [('all',np.ones(len(x),bool)),('low_lt_0.2',x.vol15<.2),('mid_0.2_0.5',(x.vol15>=.2)&(x.vol15<.5)),('high_ge_0.5',x.vol15>=.5)]:
  g=x[mask&vm].groupby('horizon').agg(n=('ret','size'),mean_range=('range','mean'),mean_ret=('ret','mean'),signed_ret=('signed','mean'),continuation=('cont','mean')).reset_index();g['group']=name;g['vol_bucket']=vb;rows.append(g)
out=pd.concat(rows,ignore_index=True);out.to_csv(R/'flow_diagnostics.csv',index=False)
print(out[(out.horizon==15)&(out.vol_bucket=='all')].to_string(index=False))
