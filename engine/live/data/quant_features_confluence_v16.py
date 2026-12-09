"""V1.6 causal PRE confluence, fixed outcome labels and multiscale CVD structure.
No fills, L2 inference or future-based feature selection. All timestamps are closes.
"""
import numpy as np
import pandas as pd
from engine.live.data import quant_features_orderflow_v14 as of
from engine.live.data.quant_features_orderflow_v15 import align
from engine.live.data.quant_features_geometry_v12 import PROFILES

VERSION='UQ_CONFLUENCE_V16'
SCALES=(24,48,96,120)
KEYS=['symbol','tf','direction','pair_id']
BASE_PATTERNS=('cvd_div','delta_div','volume_div','weak_i2_volume','counter_valley','poc_shift','footprint_edge_div','footprint_stack_div','exhaustion','capitulation_proxy','absorption_proxy','triple_anchor','triple_extreme90','cvd_and_footprint','cvd_and_volume','cvd_and_delta')
SCALE_PATTERNS=('price_cvd_div','triple','triple_extreme','exhaustion','absorption_proxy','cvd_level_break','cvd_trend_break')
PATTERNS=tuple('p_'+k for k in BASE_PATTERNS)+tuple(f'p_{k}_{n}' for n in SCALES for k in SCALE_PATTERNS)

def finite(*x):return bool(np.isfinite(x).all())
def flag(cond,known=True):return float(bool(cond)) if known else np.nan

def cohort_flags(e):
    """Selection BEFORE period/coverage/outcome. All physical H1/H2 identities retained in export."""
    f=e[e.stage.eq('FORMATION')].copy();keys=['symbol','tf','direction']
    if f.duplicated(KEYS).any():raise ValueError('duplicate formation')
    for name,rule in [('ALL',None),*PROFILES.items()]:
        z=f if rule is None else f[f[rule[0]].ge(rule[1])]
        ids=z.sort_values(['h2_ms','anchor_ms','pair_id']).drop_duplicates(keys+['anchor_ms']).drop_duplicates(keys+['h2_ms']).pair_id
        # pair ids are unique within symbol/run; assert to prevent cross-key leakage
        if f.pair_id.duplicated().any():raise ValueError('nonunique pair_id')
        f['cohort_'+name]=f.pair_id.isin(ids)
    return f

def outcome(mfe,mae,ret,good=1.,safe=.5,weak=.5,bad=1.):
    """Exclusive descriptive outcomes in caller-selected units, positive MAE magnitude."""
    m,a,r=np.broadcast_arrays(np.asarray(mfe,float),np.asarray(mae,float),np.asarray(ret,float));out=np.full(m.shape,'CENSORED',dtype=object)
    v=np.isfinite(m)&np.isfinite(a)&np.isfinite(r)&(m>=0)&(a>=0)
    out[v]='MIXED';out[v&(m<weak)]='NO_FOLLOWTHROUGH';out[v&(a>=bad)&(r<=0)]='ADVERSE'
    out[v&(m>=good)&(a<=safe)&(r>0)]='GOOD_LOW_ADVERSE'
    return out

def pivots(v,seg,left=2,right=2,sign=1):
    """Return physical pivot indices; caller must enforce index+right <= decision."""
    v=np.asarray(v,float)*sign;seg=np.asarray(seg,float);n=len(v)
    if n<left+right+1:return np.empty(0,int)
    a=np.lib.stride_tricks.sliding_window_view(v,left+right+1);s=np.lib.stride_tricks.sliding_window_view(seg,left+right+1)
    ok=np.isfinite(a).all(axis=1)&np.isfinite(s).all(axis=1)&(s==s[:,:1]).all(axis=1)&(a[:,left]>=a[:,:left].max(axis=1))&(a[:,left]>a[:,left+1:].max(axis=1))
    return np.flatnonzero(ok)+left

def structure_context(b,t,x):
    b=np.asarray(b,float);t=np.asarray(t,np.int64);x=x.reset_index(drop=True)
    if len(b)!=len(x) or not np.array_equal(t,x.close_ms.to_numpy()):raise ValueError('unaligned context')
    return dict(b=b,t=t,x=x,seg=x.segment.to_numpy(float),cv=x.close.to_numpy(float),d=x.delta_quote.to_numpy(float),q=(x.buy_quote+x.sell_quote).to_numpy(float),pv={sg:pivots(b[:,1 if sg==1 else 2],x.segment,sign=sg) for sg in (1,-1)},cp={sg:pivots(x.close,x.segment,sign=sg) for sg in (1,-1)})

def confirmed(ix,l,i):return ix[np.searchsorted(ix,l):np.searchsorted(ix,i-2,side='right')]

def structure_at(c,i,n,sg,details=False):
    """Scale features at close i; pivots known after two bars. Multiple horizontal
    levels, and last two compatible CVD pivots per side, no level across a gap.
    For confluence, break is against the ORIGINAL impulse (support break SHORT).
    All prior pivots within scale tested against latest confirmed price pivot.
    """
    keys=['price_cvd_div','triple','triple_extreme','exhaustion','absorption_proxy','cvd_level_break','cvd_trend_break']
    f={'p_'+k+f'_{n}':np.nan for k in keys};f.update({f'cvd_prior_pivots_{n}':np.nan,f'cvd_level_contacts_{n}':np.nan,f'cvd_active_levels_{n}':np.nan,f'cvd_progress_pct_{n}':np.nan,f'aligned_delta_pct_{n}':np.nan,f'efficiency_{n}':np.nan})
    l=i-n+1;b=c['b'];s=c['seg'];cv=c['cv'];d=c['d'];q=c['q'];events=[]
    if l<0 or not np.isfinite(s[i]) or not np.all(s[l:i+1]==s[i]) or not np.isfinite(b[l:i+1,:6]).all():return f,events
    for k in keys:f['p_'+k+f'_{n}']=0.
    col=1 if sg==1 else 2;pv=confirmed(c['pv'][sg],l+2,i);cvp=confirmed(c['cp'][-sg],l+2,i)
    f[f'cvd_prior_pivots_{n}']=max(0,len(pv)-1)
    # Only recent pivot (within 1/4 scale) is a current PRE context divergence.
    if len(pv)>1 and i-(pv[-1]+2)<=n//4:
        j=pv[-1];ks=pv[:-1];eligible=(sg*(b[j,col]-b[ks,col])>0)&(sg*(cv[j]-cv[ks])<0)
        tri=eligible&np.isfinite(b[ks,6])&np.isfinite(b[j,6])&(sg*(b[j,6]-b[ks,6])<0)
        ext=tri&((b[ks,6]>=85) if sg==1 else (b[ks,6]<=15))
        f[f'p_price_cvd_div_{n}']=flag(eligible.any());f[f'p_triple_{n}']=flag(tri.any(),np.isfinite(b[j,6]) and np.isfinite(b[ks,6]).all());f[f'p_triple_extreme_{n}']=flag(ext.any(),np.isfinite(b[j,6]) and np.isfinite(b[ks,6]).all())
        if details:
            for k in ks[eligible]:events.append(dict(kind='PRICE_CVD_MULTI',known_ms=int(c['t'][j+2]),pivot_ms=int(c['t'][j]),prior_ms=int(c['t'][k]),scale=n,side='SHORT' if sg==1 else 'LONG',value=float(cv[j]),reference=float(cv[k])))
    # Horizontal levels retained independently; level touch tolerance fixed from
    # 24 bars available at confirmation, not the future. Invalidation on close.
    br=-sg;active=contacts=0;broken=False;trendbroken=False
    for j in cvp:
        known=j+2;level=cv[j];tol=.1*np.median(np.abs(d[max(0,known-23):known+1][s[max(0,known-23):known+1]==s[known]]));w=cv[known+1:i+1]
        if br*(cv[known]-level)>tol:continue
        crossed=np.flatnonzero(br*(w-level)>tol)
        end=known+1+int(crossed[0]) if len(crossed) else i
        # Contacts counted as entries into tolerance band before first break.
        touch=np.abs(cv[known+1:(end if len(crossed) else i+1)]-level)<=tol
        cnt=int(np.count_nonzero(touch & ~np.r_[False,touch[:-1]])) if len(touch) else 0
        contacts+=cnt;active+=int(not len(crossed));recent=bool(len(crossed) and i-end<n//4);broken|=recent
        if details:events.append(dict(kind='CVD_HORIZONTAL',known_ms=int(c['t'][known]),pivot_ms=int(c['t'][j]),prior_ms=None,scale=n,side='SHORT' if sg==1 else 'LONG',value=float(level),reference=float(level),end_ms=int(c['t'][end]),contacts=cnt,broken=bool(len(crossed))))
    # Candidate trendlines must not already have broken at confirmation.
    # Test nonconsecutive anchors among last 8 pivots, choose most recent valid one per endpoint.
    for pos,j in enumerate(cvp[1:],1):
        known=j+2
        for k in cvp[max(0,pos-8):pos][::-1]:
            slope=(cv[j]-cv[k])/(j-k);tol=.1*np.median(np.abs(d[max(0,known-23):known+1][s[max(0,known-23):known+1]==s[known]]));xx=np.arange(k,known+1);line=cv[k]+slope*(xx-k)
            if np.any(br*(cv[xx]-line)>tol):continue
            xx=np.arange(known+1,i+1);line=cv[k]+slope*(xx-k);cross=np.flatnonzero(br*(cv[xx]-line)>tol);end=int(xx[cross[0]]) if len(cross) else i
            trendbroken|=bool(len(cross) and i-end<n//4)
            if details:events.append(dict(kind='CVD_TRENDLINE',known_ms=int(c['t'][known]),pivot_ms=int(c['t'][j]),prior_ms=int(c['t'][k]),scale=n,side='SHORT' if sg==1 else 'LONG',value=float(cv[j]),reference=float(cv[k]),end_ms=int(c['t'][end]),contacts=int(np.sum(np.abs(cv[xx[:len(xx) if not len(cross) else cross[0]]]-line[:len(xx) if not len(cross) else cross[0]])<=tol)),broken=bool(len(cross))))
            break
    f[f'cvd_level_contacts_{n}']=contacts;f[f'cvd_active_levels_{n}']=active;f[f'p_cvd_level_break_{n}']=flag(broken);f[f'p_cvd_trend_break_{n}']=flag(trendbroken)
    # Equal disjoint halves, close progress uses first half start open.
    mid=l+n//2;v1=q[l:mid].sum();v2=q[mid:i+1].sum();p1=sg*100*(b[mid-1,3]/b[l,0]-1);p2=sg*100*(b[i,3]/b[mid-1,3]-1)
    if min(v1,v2)>0:
        d1=sg*100*d[l:mid].sum()/v1;d2=sg*100*d[mid:i+1].sum()/v2
        f[f'p_exhaustion_{n}']=flag(d1>=5 and d2<=d1-10 and p1>0 and p2<=.8*p1)
        f[f'p_absorption_proxy_{n}']=flag(d1>=5 and d2>=max(15,d1+5) and p1>0 and 0<=p2<=.5*p1)
        f[f'aligned_delta_pct_{n}']=d2;f[f'cvd_progress_pct_{n}']=p2;f[f'efficiency_{n}']=p2*10/d2 if d2>=1 else np.nan
    else:f[f'p_exhaustion_{n}']=f[f'p_absorption_proxy_{n}']=np.nan
    return f,events

def pair_features(c,row,flow):
    """Anchor confluence at FORMATION; no POST reads. CVD price pivots distinct
    from native CVD pivots. Volume/Delta/Footprint comparisons are PRE proxies."""
    t=c['t'];i=np.searchsorted(t,int(row['close_ms']));f={k:np.nan for k in PATTERNS};attrs=of.pair_flow(flow,row);f.update(attrs)
    if i>=len(t) or t[i]!=row['close_ms']:return f
    sg=1 if row['direction']=='SHORT' else -1
    for n in SCALES:f.update(structure_at(c,i,n,sg)[0])
    h1,h2=map(float,(row['rsi_h1'],row['rsi_h2']))
    # Volume is a distinct source, retained even when CVD missing.
    v=row.get('h2_vs_h1_volume',np.nan);v2=row.get('impulse2_vs_impulse1_volume',np.nan)
    f['p_volume_div']=flag(v<1,finite(v));f['p_weak_i2_volume']=flag(v2<.8,finite(v2))
    if attrs[of.STATUS]!='OK':return f
    def a(k):return attrs.get(k,np.nan)
    def put(k,cond,*vals):f['p_'+k]=flag(cond,finite(*vals))
    cv=a('cvd_h2_minus_h1');change=a('h2_vs_h1_aligned_delta_change');val=a('pb_aligned_delta_pct');p1=a('h1_poc_rel');p2=a('h2_poc_rel');edge='upper_delta_pct' if sg==1 else 'lower_delta_pct';ed1=a('h1_'+edge);ed2=a('h2_'+edge);stack='buy_stack' if sg==1 else 'sell_stack';s1=a('h1_'+stack);s2=a('h2_'+stack)
    put('cvd_div',sg*cv<0,cv);put('delta_div',change<0,change);put('counter_valley',val>=10,val);put('poc_shift',sg*(p2-p1)<0,p1,p2);put('footprint_edge_div',sg*(ed2-ed1)<0,ed1,ed2);put('footprint_stack_div',s2<s1,s1,s2)
    for dst,src in [('exhaustion','mechanism_exhaustion'),('capitulation_proxy','mechanism_capitulation'),('absorption_proxy','mechanism_absorption_proxy')]:put(dst,a(src)==1,a(src))
    put('triple_anchor',sg*cv<0 and sg*(h2-h1)<0,cv,h1,h2);put('triple_extreme90',sg*cv<0 and sg*(h2-h1)<0 and (h1>=90 if sg==1 else h1<=10),cv,h1,h2)
    for dst,src in [('cvd_and_footprint','footprint_edge_div'),('cvd_and_volume','volume_div'),('cvd_and_delta','delta_div')]:put(dst,f['p_cvd_div']==1 and f['p_'+src]==1,f['p_cvd_div'],f['p_'+src])
    return f

def reconfirmations(c,row):
    """POST only; compare both original H2 and prior confirmed new extreme.
    CVD unknown across gaps, RSI still separately available. Causal known_ms."""
    t=c['t'];b=c['b'];cv=c['cv'];seg=c['seg'];sg=1 if row.direction=='SHORT' else -1;col=1 if sg==1 else 2
    orig=int(np.searchsorted(t,row.h2_ms));cut=int(np.searchsorted(t,row.close_ms));last=orig;out=[]
    if orig>=len(t) or t[orig]!=row.h2_ms or cut>=len(t) or t[cut]!=row.close_ms:return pd.DataFrame()
    # Price pivots independent of flow gaps, no comparison across missing price.
    prseg=np.cumsum(~np.isfinite(b[:,col])).astype(float);prseg[~np.isfinite(b[:,col])]=np.nan
    for j in pivots(b[:,col],prseg,sign=sg):
        i=j+2
        if j<=cut or prseg[j]!=prseg[orig] or sg*(b[j,col]-b[last,col])<=0:continue
        r=dict(known_ms=int(t[i]),pivot_ms=int(t[j]),price=float(b[j,col]),rsi=float(b[j,6]),cvd=float(cv[j]),prior_ms=int(t[last]),original_ms=int(t[orig]))
        for name,k in [('original',orig),('previous',last)]:
            same=np.isfinite(seg[j]) and seg[k]==seg[j] and seg[i]==seg[j];r['rsi_div_'+name]=flag(sg*(b[j,6]-b[k,6])<0,finite(b[j,6],b[k,6]));r['cvd_div_'+name]=flag(sg*(cv[j]-cv[k])<0,same);r['price_extension_pct_'+name]=sg*100*(b[j,col]/b[k,col]-1)
        out.append(r);last=j
    return pd.DataFrame(out)
