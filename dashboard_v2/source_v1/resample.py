import pandas as pd,pathlib as P
ROOT=P.Path(__file__).resolve().parent
def reconstruct(d,w):
 # UTC aligned, require all contiguous source slots, right edge is availability
 d=d.copy();d['bucket']=d.time//(w*60000)*(w*60000)
 o=d.groupby('bucket').agg(open=('open','first'),high=('high','max'),low=('low','min'),close=('close','last'),volume=('volume','sum'),quote=('quote','sum'),trades=('trades','sum'),taker_base=('taker_base','sum'),taker_quote=('taker_quote','sum'),count=('time','size'),first=('time','first'),last=('time','last')).reset_index()
 o=o[(o['count']==w)&(o['first']==o.bucket)&(o['last']==o.bucket+(w-1)*60000)].copy();o['available_at']=o.bucket+w*60000
 return o
if __name__=='__main__':
 out=[]
 for p in sorted((ROOT/'data').glob('*.parquet')):
  d=pd.read_parquet(p)
  for w in [5,15,30,60,240,1440]:
   a=reconstruct(d,w);out.append({'file':p.name,'minutes':w,'complete_bars':len(a),'first_available':a.available_at.min(),'last_available':a.available_at.max()})
 pd.DataFrame(out).to_csv(ROOT/'results/resample_audit.csv',index=False)
