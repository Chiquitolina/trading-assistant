"""Read LONG candidates from complete or sparse V1.6 case shards."""
import pandas as pd

KEY = ['symbol','pair_id','entry_ms','close_ms']
RSI = ['rsi_h1','rsi_h2','delta_rsi']
ATTR = [*RSI,'flow_status']
OUTPUT = [*KEY,*ATTR,'direction']


def read_candidates(path, original_events):
    cols = [*OUTPUT,'tf','cohort_M1>=10','p_exhaustion_24']
    z = pd.read_csv(path,usecols=lambda c:c in cols)
    if z.empty:
        return pd.DataFrame(columns=OUTPUT)
    for col in set(cols)-set(RSI):
        if col not in z:
            raise ValueError(f'{path}: falta {col} en el catálogo de casos')
    eligible = (z.tf.eq(3) & z.direction.eq('LONG') & z['cohort_M1>=10'].eq(True)
                & z.p_exhaustion_24.eq(1))
    z = z.loc[eligible].reindex(columns=cols).copy()
    missing = z[RSI].isna().any(axis=1)
    if missing.any():
        events = original_events()
        src = events.loc[events.stage.eq('FORMATION') & events.tf.eq(3) &
                         events.direction.eq('LONG'), KEY+RSI]
        recovered = z.loc[missing,KEY].merge(src,on=KEY,how='left',validate='one_to_one')
        if recovered[RSI].isna().any().any():
            raise ValueError(f'{path}: RSI incompleto en las formaciones originales')
        for col in RSI:
            z.loc[missing,col] = z.loc[missing,col].fillna(pd.Series(
                recovered[col].to_numpy(),index=z.index[missing]))
    keep = z.rsi_h1.gt(10) & z.rsi_h1.le(15) & z.delta_rsi.between(3,10)
    return z.loc[keep,OUTPUT]
