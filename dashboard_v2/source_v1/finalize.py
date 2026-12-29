import pandas as pd,numpy as np,json,pathlib as P,argparse
R=P.Path(__file__).resolve().parent/'results'
def weighted(d, keys):
 cols=[c for c in d if c not in keys+['symbol','day','horizon','cohort','n','median_range'] and pd.api.types.is_numeric_dtype(d[c])]
 a=d[keys+['n']].copy()
 for c in cols:a[c]=d[c]*d.n
 g=a.groupby(keys,as_index=False).sum()
 for c in cols:g[c]/=g.n
 return g
def merge(month,shards):
 for name in ['daily','asset','barriers','cohorts']:
  x=pd.concat([pd.read_csv(R/f'{name}-{month}-part{i}.csv') for i in range(shards)],ignore_index=True)
  x.to_csv(R/f'{name}-{month}.csv',index=False)
  if name=='daily':daily=x
  if name=='cohorts':coh=x
  if name=='barriers':bar=x
 candles=sum([json.loads((R/f'candles-{month}-part{i}.json').read_text()) for i in range(shards)],[])
 (R/f'candles-{month}.json').write_text(json.dumps(candles,separators=(',',':')))
 flow=pd.concat([pd.read_parquet(R/f'flow15-{month}-part{i}.parquet') for i in range(shards)],ignore_index=True)
 flow['rank_quote_pct']=flow.groupby('time').quote60.rank(pct=True)
 flow['breadth']=flow.ret60.gt(0).groupby(flow.time).transform('mean')
 flow['dispersion']=flow.groupby('time').ret60.transform('std')
 flow['panel_n']=flow.groupby('time').symbol.transform('size')
 flow.to_parquet(R/f'flow15-{month}.parquet',index=False)
 total=weighted(daily,['horizon']); total.to_csv(R/'horizon_summary.csv',index=False)
 e=json.loads((R/'exchange_info.json').read_text()); types={s['symbol']:s.get('underlyingType','unknown') for s in e['symbols']}; coins={s for s,t in types.items() if t=='COIN'}
 weighted(daily[daily.symbol.isin(coins)],['horizon']).to_csv(R/'horizon_crypto_only.csv',index=False)
 weighted(coh[coh.symbol.isin(coins)],['cohort','horizon']).to_csv(R/'cohort_crypto_only.csv',index=False)
 pd.DataFrame({'symbol':daily.symbol.unique(),'underlying_type':[types.get(s,'unknown') for s in daily.symbol.unique()]}).to_csv(R/'asset_types.csv',index=False)

 days=weighted(daily,['day','horizon']); days.to_csv(R/'day_summary.csv',index=False)
 asset=weighted(daily,['symbol','horizon']);asset.to_csv(R/'symbol_summary.csv',index=False)
 b=bar.groupby(['horizon','barrier_pct'],as_index=False).sum(numeric_only=True)
 for k in ['up_first','down_first','ambiguous','neither','upper_hit','lower_hit']:b[k+'_rate']=b[k]/b.n
 b['mean_first_min']=b.sum_first_min/(b.up_first+b.down_first)
 assert ((b.up_first+b.down_first+b.ambiguous+b.neither)==b.n).all()
 b.to_csv(R/'barrier_summary.csv',index=False)
 c=weighted(coh,['cohort','horizon']);c.to_csv(R/'cohort_summary.csv',index=False)
 # circular moving blocks 3 days, entire cross-section together; descriptive intervals, not multiplicity-adjusted
 cd=weighted(coh,['cohort','horizon','day']);rng=np.random.default_rng(719)
 ci=[]
 for (group,h),g in cd.groupby(['cohort','horizon']):
  g=g.sort_values('day');n=len(g);start=rng.integers(0,n,size=(1000,int(np.ceil(n/3))));idx=((start[:,:,None]+np.arange(3))%n).reshape(1000,-1)[:,:n]
  w=g.n.to_numpy()[idx];v=g.signed_ret.to_numpy()[idx];a=(v*w).sum(1)/w.sum(1);ci.append(dict(cohort=group,horizon=h,days=n,lo=np.quantile(a,.025),hi=np.quantile(a,.975)))
 c=c.merge(pd.DataFrame(ci),on=['cohort','horizon']);c.to_csv(R/'cohort_summary.csv',index=False)
 # panel at each timestamp; viewer flow ranking after close only
 ff=flow[['symbol','time','ret60','quote60','imb60','rank_quote_pct','breadth','dispersion','panel_n']].copy()
 ff['day']=pd.to_datetime(ff.time-60000,unit='ms',utc=True).dt.strftime('%Y-%m-%d')
 # daily top aggregated observed turnover; no signal
 top=ff.groupby(['day','symbol'],as_index=False).agg(quote60=('quote60','sum'),mean_ret60=('ret60','mean'),imb60=('imb60','mean'))
 top=top.sort_values(['day','quote60'],ascending=[True,False]).groupby('day').head(10)
 market=ff.drop_duplicates('time').groupby('day',as_index=False).agg(breadth=('breadth','mean'),dispersion=('dispersion','mean'),panel_n=('panel_n','mean'))
 market.to_csv(R/'market_daily.csv',index=False);top.to_csv(R/'flow_top_daily.csv',index=False)
 def records(df):return json.loads(df.round(6).to_json(orient='records'))
 data={'month':month,'total':records(total),'days':records(days),'asset':records(asset),'barriers':records(b),'cohorts':records(c),'market':records(market),'top':records(top),'candles':candles,'coverage':records(pd.read_csv(R/f'coverage-{month}.csv'))}
 (R/'viewer_data.json').write_text(json.dumps(data,separators=(',',':'),allow_nan=False))
 print(total.to_string(index=False));print(c[c.horizon.isin([5,15,60])][['cohort','horizon','n','continuation','signed_ret','lo','hi']].to_string(index=False))
if __name__=='__main__':
 a=argparse.ArgumentParser();a.add_argument('--month',default='2026-11');a.add_argument('--shards',type=int,default=8);x=a.parse_args();merge(x.month,x.shards)
