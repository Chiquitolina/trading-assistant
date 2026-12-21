"""Paired controls, sensitivity to outliers and time to leave the leaders."""
import numpy as np
import pandas as pd


def diagnostics(panel, out):
    p=panel[['ts','symbol','open','rank_flow','rank_1h','rank_4h','ret_1h','ret_4h',
             'top_minutes','high','low','state','acceleration','share_change','btc_1h']].sort_values(['symbol','ts']).reset_index(drop=True)
    g=p.groupby('symbol',observed=True)
    eligible=p.rank_flow.notna() & p.ts.dt.minute.mod(15).eq(0)
    dates=p.ts[eligible].drop_duplicates().sort_values()
    cut=dates.iloc[int(.7*len(dates))]
    print('Corte',cut,flush=True)
    q=p[eligible].copy()
    q['day']=q.ts.dt.normalize()
    q['h1']=q.rank_1h<=10
    q['h4']=q.rank_4h<=10
    q['both']=q.h1 & q.h4
    q['flow']=q.rank_flow<=10
    q['persistent']=q.h1 & q.top_minutes.ge(30)
    q['entrant']=q.h1 & q.top_minutes.eq(5)
    q['fast']=q.flow & q.acceleration.gt(1)
    q['slow']=q.flow & q.acceleration.le(1)
    q['gaining']=q.flow & q.share_change.gt(0)
    q['bearish']=q.state.eq('Distribution')
    q['emerging']=q.state.eq('Emerging')
    q['expansion']=q.state.eq('Expansion')
    q['exhaustion']=q.state.eq('Exhaustion')
    q['weak_btc']=q.flow & (q.btc_1h<0)
    momentum=q.groupby('ts').ret_1h.rank(ascending=False)+q.groupby('ts').ret_4h.rank(ascending=False)
    q['momentum']=momentum.groupby(q.ts).rank(method='first').le(10)
    q['universe']=True
    results=[];byday=[];samples=[];differences=[]
    entry=g.open.shift(-2).loc[q.index]
    rng=np.random.default_rng(721)
    for h in [15,60,240]:
        n=h//5
        end=q.ts+pd.Timedelta(minutes=h+10)
        valid=g.ts.shift(-n-2).loc[q.index].eq(end)
        q['gross']=((g.open.shift(-n-2).loc[q.index]/entry-1)*10000).where(valid)
        q['btc']=q.gross.where(q.symbol=='BTCUSDT').groupby(q.ts).transform('first')
        q['mfe']=10000*(p.high.iloc[::-1].rolling(n).max().iloc[::-1].shift(-2).loc[q.index]/entry-1)
        q['mae']=10000*(p.low.iloc[::-1].rolling(n).min().iloc[::-1].shift(-2).loc[q.index]/entry-1)
        q['still_top']=g.rank_1h.shift(-n).loc[q.index].le(10)
        for split,mask in [('development',end.lt(cut)),('holdout',q.ts.ge(cut))]:
            sub=q[mask & q.gross.notna()].copy()
            daily={}
            for tag in ['universe','h1','h4','both','flow','momentum','persistent','entrant',
                        'fast','slow','gaining','bearish','emerging','expansion','exhaustion','weak_btc']:
                a=sub[sub[tag]].copy()
                if a.empty:continue
                a['net']=a.gross-12
                d=a.groupby('day').net.mean()
                daily[tag]=d
                contrib=a.groupby('symbol',observed=True).net.sum()
                keep=a.symbol!=contrib.idxmax()
                byday.extend(dict(split=split,horizon=h,group=tag,day=str(date.date()),net_bps=value)
                             for date,value in d.items())
                distinct=a.loc[(a.ts.astype('int64')//60000000000)%h==0]
                results.append(dict(split=split,horizon=h,group=tag,n=len(a),symbols=len(contrib),
                    days=len(d),positive_days=(d>0).sum(),net=a.net.mean(),median=a.net.median(),
                    winsor=a.net.clip(*a.net.quantile([.01,.99])).mean(),best_symbol=contrib.idxmax(),
                    without_best_symbol=a.net[keep].mean(),without_best_day=a.net[a.day!=d.idxmax()].mean(),
                    spaced_n=len(distinct),spaced_net=distinct.net.mean(),mfe=a.mfe.mean(),mae=a.mae.mean(),
                    reach_60bp=(a.mfe>=60).mean()*100,vs_btc=(a.gross-a.btc).mean(),
                    still_top10_pct=a.still_top.mean()*100))
                if tag=='both' and h==60:
                    samples.append(a[['ts','symbol','rank_1h','rank_4h','rank_flow','top_minutes','gross','net','mfe','mae']].assign(split=split))
            for x,y in [('both','universe'),('flow','momentum'),('persistent','entrant'),('fast','slow')]:
                if x not in daily or y not in daily:continue
                diff=(daily[x]-daily[y]).dropna().to_numpy()
                if not len(diff):continue
                low,high=np.percentile(rng.choice(diff,(5000,len(diff))).mean(axis=1),[2.5,97.5])
                differences.append(dict(split=split,horizon=h,a=x,b=y,days=len(diff),mean_bps=diff.mean(),
                                       lower=low,upper=high))
    for name,data in [('robustness',results),('daily',byday),('paired',differences)]:
        pd.DataFrame(data).to_csv(out/(name+'.csv'),index=False)
    if samples:pd.concat(samples).to_csv(out/'both_60.csv',index=False)
