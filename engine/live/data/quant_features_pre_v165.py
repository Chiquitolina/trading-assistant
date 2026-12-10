"""Retrospective diagnostics on a closed allowlist of formation-time features."""
import numpy as np
import pandas as pd

IDENTITY = ['symbol','pair_id','direction','close_ms','entry_ms','periodo']
NUMERIC = {'rsi_h1':'RSI6 del primer extremo','rsi_h2':'RSI6 del segundo extremo',
           'delta_rsi':'Divergencia de RSI6 (puntos)','rsi_dip':'Rebote intermedio de RSI6',
           'h2_delta_pct':'Delta (%) del segundo extremo','h2_poc_rel':'POC relativo del segundo extremo',
           'i2_aligned_delta_pct':'Delta alineado (%) del segundo impulso',
           'volume_rel20':'Volumen relativo a las 20 velas anteriores',
           'volume_slot_rel':'Volumen relativo por franja','impulse_atr':'Impulso en ATR',
           'speed_ratio':'Velocidad segundo / primer impulso','gap_bars':'Velas entre extremos'}
for scale in (24,48,96,120):
    NUMERIC[f'aligned_delta_pct_{scale}'] = f'Delta alineado (%) · escala {scale}'
    NUMERIC[f'cvd_level_contacts_{scale}'] = f'Contactos con niveles CVD · escala {scale}'


def join_pre(trades, cases, patterns):
    available = [f for f in [*NUMERIC,*patterns] if f in cases]
    if trades[IDENTITY].isna().any().any() or cases[IDENTITY].isna().any().any():
        raise ValueError('Identidad incompleta.')
    joined = trades.merge(cases[IDENTITY+available], on=IDENTITY, how='left',
                          validate='one_to_one', indicator=True)
    if not joined['_merge'].eq('both').all() or not np.isfinite(joined.neto_pct).all():
        raise ValueError('No se pudieron reconciliar las operaciones con sus datos PRE.')
    return joined.drop(columns='_merge')


def rate(ok):
    return 100 * ok.mean() if len(ok) else np.nan


def compare(joined, patterns):
    binary, numeric = [], []
    for period, frame in joined.groupby('periodo',sort=False):
        target = frame.neto_pct
        win, loss = target.gt(0), target.lt(0)
        for col in [*patterns,'rsi_extremo_10_90']:
            if col == 'rsi_extremo_10_90':
                if 'rsi_h1' not in frame:
                    continue
                r = frame.rsi_h1
                x = (frame.direction.eq('LONG') & r.le(10) |
                     frame.direction.eq('SHORT') & r.ge(90)).astype(float).where(np.isfinite(r))
            elif col in frame:
                x = frame[col]
            else:
                continue
            yes,no = x.eq(1),x.eq(0)
            a,b = target[yes],target[no]
            both = bool(len(a) and len(b))
            binary.append(dict(periodo=period,patron=col,con=len(a),sin=len(b),
                               desconocido=int((~(yes|no)).sum()),activos_con=frame.loc[yes,'symbol'].nunique(),
                               activos_sin=frame.loc[no,'symbol'].nunique(),ganan_con=int(a.gt(0).sum()),
                               ganan_sin=int(b.gt(0).sum()),positivos_con_pct=rate(a.gt(0)),
                               positivos_sin_pct=rate(b.gt(0)),dif_positivos_pp=rate(a.gt(0))-rate(b.gt(0)),
                               retorno_con_pct=a.mean(),retorno_sin_pct=b.mean(),
                               comparacion='Disponible' if both else 'Sin contraste'))
        for col,label in NUMERIC.items():
            if col not in frame:
                continue
            x = pd.to_numeric(frame[col],errors='coerce').replace([np.inf,-np.inf],np.nan)
            a,b = x[win].dropna(),x[loss].dropna()
            values = pd.concat([a,b],ignore_index=True)
            n,m = len(a),len(b)
            # Mann–Whitney ordering with half credit for ties.
            auc = ((values.rank().iloc[:n].sum()-n*(n+1)/2)/(n*m)) if n and m else np.nan
            numeric.append(dict(periodo=period,atributo=col,descripcion=label,ganadoras=n,perdedoras=m,
                                sin_dato=int(x.isna().sum()),neutras_con_dato=int((target.eq(0)&x.notna()).sum()),
                                mediana_ganan=a.median() if n else np.nan,
                                mediana_pierden=b.median() if m else np.nan,
                                prob_mayor_en_ganadora_pct=100*auc))
    return pd.DataFrame(binary), pd.DataFrame(numeric)
