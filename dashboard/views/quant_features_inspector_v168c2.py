"""Read-only inspector for the V1.6 chart. No engine imports or historical replay."""
from pathlib import Path
from functools import lru_cache
import hashlib
import json
import math
import pandas as pd

A = 'UQ_FEATURE_INTELLIGENCE_V168_A'
C = 'UQ_CONTEXT_STRUCTURE_V168_C'
C1 = 'UQ_CONTEXT_STRUCTURE_V168_C1'
KEY = ('symbol', 'pair_id', 'tf', 'direction', 'close_ms', 'entry_ms')
FILES = {C: 'signals_context.csv.gz', C1: 'signals_c1.csv.gz'}


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def manifest(folder):
    folder = Path(folder)
    if (folder / 'RUNNING').exists():
        raise ValueError('Corrida en ejecución')
    raw = (folder / 'summary.json').read_bytes()
    d = json.loads(raw)
    if d.get('phase') != 'COMPLETE':
        raise ValueError('Corrida no completa')
    return d, hashlib.sha256(raw).hexdigest()


def parent_of(folder, d, version):
    """Resolve a sibling only; original absolute paths are not followed."""
    p = Path(folder).parent / Path(d['source']).name
    m, digest = manifest(p)
    if digest != d['source_sha256'] or m['version'] != version:
        raise ValueError('Manifiesto padre no coincide: ' + p.name)
    return p, m


def ancestry(folder, d, root_name, root_digest, parent_name, parent_digest, dataset_digest):
    if d['version'] not in FILES or not dataset_digest or d.get('dataset_sha256') != dataset_digest:
        raise ValueError('Dataset diferente')
    if d['version'] == C1:
        folder, d = parent_of(folder, d, C)
        if d.get('dataset_sha256') != dataset_digest:
            raise ValueError('Dataset padre diferente')
    _, a = parent_of(folder, d, A)
    if (Path(a['source']).name != root_name or a['source_sha256'] != root_digest or
        Path(a['parent']).name != parent_name or a['parent_sha256'] != parent_digest):
        raise ValueError('Fuente V1.6 o padre de formaciones diferente')
    return a


def identity(row):
    def exact_int(v):
        n = int(v)
        if float(v) != n:
            raise ValueError('Identidad no entera')
        return n
    return (str(row['symbol']), str(row['pair_id']), exact_int(row['tf']),
            str(row['direction']), exact_int(row['close_ms']), exact_int(row['entry_ms']))


def discover(root, m, run):
    root, run = Path(root).resolve(), Path(run).resolve()
    _, digest = manifest(root)
    parents = [p for p in m['parents'] if p['name'] == run.name]
    if len(parents) != 1 or sha(run/'summary.json') != parents[0]['summary_sha256']:
        raise ValueError('Padre de casos no verificable')
    found, warnings = [], []
    for folder in sorted(root.parent.iterdir()):
        if not folder.is_dir() or not (folder/'summary.json').is_file():
            continue
        try:
            raw = json.loads((folder/'summary.json').read_text())
            if raw.get('version') not in FILES:
                continue
            d, digest_child = manifest(folder)
            a = ancestry(folder, d, root.name, digest, run.name, parents[0]['summary_sha256'], m.get('dataset_sha256'))
            found.append((folder, d, digest_child, a))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            warnings.append(f'{folder.name}: {exc}')
    return found, warnings


@lru_cache(maxsize=4)
def _load(path, digest, size, mtime_ns, ctime_ns):
    if sha(path) != digest:
        raise ValueError('Hash de señales incorrecto')
    frame = pd.read_csv(path, low_memory=False, dtype={'symbol': str, 'pair_id': str, 'direction': str})
    if not set(KEY).issubset(frame.columns) or frame[list(KEY)].isna().any().any():
        raise ValueError('Identidades incompletas')
    frame = frame.set_index(list(KEY), drop=False, verify_integrity=True)
    return frame


def snapshot(folder, d, row):
    path = Path(folder) / FILES[d['version']]
    stat = path.stat()
    frame = _load(str(path), d['file_hashes'][path.name], stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    key = identity(row)
    if key not in frame.index:
        return None
    result = frame.loc[key, :].copy()
    if isinstance(result, pd.DataFrame):
        raise ValueError('Identidad ambigua')
    close = key[4]
    required = ['context_asof_ms', 'structure_asof_ms'] + (['hllx_asof_ms'] if d['version'] == C1 else [])
    for col in required:
        if pd.isna(result.get(col)) or float(result[col]) != close:
            raise ValueError('Snapshot no coincide con cierre: ' + col)
    for col in result.index:
        if col.startswith('context_close_') or col.endswith('_boundary_ms') or col == 'hllx_near_created_ms':
            if pd.notna(result[col]) and float(result[col]) > close:
                raise ValueError('Tiempo futuro: ' + col)
    return result


def value(row, field, fmt='text'):
    v = row.get(field)
    if v is None or pd.isna(v):
        return 'Sin dato'
    if fmt == 'flag':
        if str(v).lower() in ('true', 'yes', '1', '1.0'): return 'Sí'
        if str(v).lower() in ('false', 'no', '0', '0.0'): return 'No'
        return 'Desconocido'
    if fmt == 'text': return str(v)
    try:
        x = float(v)
        if not math.isfinite(x): return 'Sin dato'
        if fmt == 'pct': return f'{x:+.2f} %'
        if fmt == 'distance': return f'{x:.2f} %'
        if fmt == 'int': return f'{x:.0f}'
        if fmt == 'price': return f'{x:.10g}'
        return f'{x:.2f}'
    except (TypeError, ValueError): return 'Sin dato'


def card_specs(row, enriched):
    """Explicit display allowlist. No outcome or account fields in PRE."""
    b = enriched if enriched is not None else {}
    def get_raw(k, fmt='text'):
        v = value(row, k, fmt)
        return value(b, k, fmt) if v == 'Sin dato' else v
    def raw_fields(items): return [(label, get_raw(k, fmt)) for label,k,fmt in items]
    def ext_fields(items): return [(label, value(b,k,fmt)) for label,k,fmt in items]
    return [
      ('RSI Market · divergencia','PRE V1.6 / A',raw_fields([('RSI6 H1','rsi_h1','num'),('RSI6 H2','rsi_h2','num'),('Diferencia RSI','delta_rsi','num'),('Impulso (ATR)','impulse_atr','num'),('Exhaustion 24','p_exhaustion_24','flag')])),
      ('Order Flow · CVD y Delta','PRE V1.6',raw_fields([('Flow','flow_status','text'),('Divergencia CVD','p_cvd_div','flag'),('Divergencia Delta','p_delta_div','flag'),('Delta H2','h2_delta_pct','pct'),('Delta valle','valley_delta_pct','pct'),('Delta alineado 24','aligned_delta_pct_24','pct')])),
      ('Footprint','PRE V1.6 · agregados',raw_fields([('Edge divergence','p_footprint_edge_div','flag'),('Stack divergence','p_footprint_stack_div','flag'),('POC relativo H2','h2_poc_rel','num'),('Stack compras H2','h2_buy_stack','int'),('Stack ventas H2','h2_sell_stack','int')])),
      ('Volumen y geometría','PRE V1.6',raw_fields([('Volumen H2/H1','h2_vs_h1_volume','num'),('Volumen relativo','volume_rel20','num'),('Retroceso (%) del impulso','pullback_impulse_pct','num'),('Altura (ATR)','height_atr','num'),('Relación de velocidad','speed_ratio','num')])),
      ('BTC Context','C / C.1 · cierre de señal',ext_fields([('Alineación con trade','btc_trade_alignment','text'),('Velocidad','btc_velocity_state','text'),('Retorno 15m móvil','ctx_btc_rolling_return_15m','pct'),('Retorno 1h móvil','ctx_btc_rolling_return_60m','pct'),('Correlación 15m','ctx_btc_correlation_15m','num'),('Beta 15m','ctx_btc_beta_15m','num')])),
      ('Market Breadth y régimen','C / C.1 · universo fijo',ext_fields([('Breadth 15m calendario','ctx_market_breadth_15m','distance'),('Cobertura 15m','market_coverage_15m','distance'),('Alineación mercado','market_alignment_15m','text'),('Ranking retorno 4h','ctx_regime_return_rank_pct_4h','num'),('Fuerza relativa BTC 15m (pp)','ctx_relative_btc_15m','num'),('Cambio Breadth móvil 15m vs −5m (pp)','evo_breadth_change_15m_lag5m','num')])),
      ('HLL Lifecycle · niveles 30m','C · nativo',ext_fields([('Niveles activos','str_hll_30m_active_count','int'),('Defensas nivel','str_hll_30m_near_defenses','int'),('Pérdidas nivel','str_hll_30m_near_losses','int'),('Dentro de niveles','str_hll_30m_inside_count','int'),('ID cercano','str_hll_30m_near_id','text')])),
      ('HLL Zones & Behavior · 30m','C.1 · nativo',ext_fields([('Distancia zona','hllx_near_distance_pct','distance'),('Episodios defendidos','hllx_near_defended','int'),('Episodios perdidos','hllx_near_lost','int'),('Estado','hllx_status','text'),('Zonas activas','hllx_active_zones','int'),('Zona cercana','hllx_near_zone_id','text'),('Score jerárquico','hllx_near_score','num'),('Última respuesta','hllx_near_last_response','text')])),
      ('Room · espacio estructural','C niveles / C.1 zonas',ext_fields([('Favorable niveles 30m','str_hll_30m_room_fav_pct','distance'),('Adverso niveles 30m','str_hll_30m_room_adv_pct','distance'),('Favorable zonas 30m','hllx_room_fav_pct','distance'),('Adverso zonas 30m','hllx_room_adv_pct','distance'),('Favorable zonas (ATR)','hllx_room_fav_atr','num'),('Adverso zonas (ATR)','hllx_room_adv_atr','num')])),
      ('RSI multitemporal','C / C.1 · velas cerradas',ext_fields([(f'RSI6 {tf}m',f'ctx_symbol_rsi6_{tf}m','num') for tf in (5,15,30,60,240)])),
      ('Multi-Swing','Pendiente de integración nativa',[]),
      ('Reaction Lab','Pendiente de integración nativa',[]),
    ]


def render(root,m,run,row,selected,h,trade=None):
    """Return True to render the original technical chart, False for summary only."""
    import streamlit as st
    key = 'uqins_'+hashlib.sha256(repr((str(root),str(run),identity(row))).encode()).hexdigest()[:20]
    st.subheader(f"{row['symbol']} · {row['direction']} · {int(row['tf'])}m")
    st.caption(f"Señal UTC: {pd.to_datetime(int(row['close_ms']),unit='ms',utc=True)} · Inspector PRE")
    layout = st.radio('Vista de la divergencia', ['Resumen + gráfico','Sólo resumen','Sólo gráfico'], horizontal=True,key=key+'_layout')
    if layout == 'Sólo gráfico': return True
    b = None; label = 'V1.6 original'; options = []; warnings = []
    try:
        found,warnings=discover(root,m,run)
        for folder,d,digest,a in found:
            try:
                snap=snapshot(folder,d,row)
                if snap is not None: options.append((folder,d,snap))
            except (OSError,ValueError,KeyError,TypeError) as exc: warnings.append(f'{folder.name}: {exc}')
        options.sort(key=lambda x: (x[1]['version']!=C1,x[0].name))
        if options:
            idx=st.selectbox('Snapshot de contexto y estructura',range(len(options)),format_func=lambda i:options[i][0].name,key=key+'_source')
            folder,d,b=options[idx];label=folder.name
    except (OSError,ValueError,KeyError,TypeError) as exc: warnings.append(str(exc))
    if b is None: st.info('Sin snapshot C/C.1 compatible para este caso. Se muestran las variables PRE originales; el resto queda sin dato.')
    else: st.caption('Snapshot congelado: '+label+' · Coincidencia exacta de señal, fuente y padre verificados. No se recalculan históricos.')
    if warnings:
        with st.expander('Fuentes no utilizadas / advertencias'): st.write(warnings)
    tabs=st.tabs(['Resumen PRE','Contexto y evolución','Estructura y Room','Ejecución / POST','CVD–Volumen 1m'])
    with tabs[0]:
        specs=card_specs(row,b)
        for i in range(0,len(specs),3):
            for col,(title,source,items) in zip(st.columns(3),specs[i:i+3]):
                with col:
                    try: container=st.container(border=True)
                    except TypeError: container=st.container()
                    with container:
                        st.markdown('**'+title+'**');st.caption(source)
                        if items:
                            for name,val in items[:3]:
                                st.caption(name);st.text(val)
                            if len(items)>3:
                                with st.expander('Más atributos'):
                                    st.dataframe(pd.DataFrame(items[3:],columns=['Variable','Valor']),hide_index=True,use_container_width=True)
                        else: st.caption('No disponible en esta versión.')
    with tabs[1]:
        if b is None: st.caption('Sin contexto histórico compatible.')
        else:
            mtf=pd.DataFrame([{'TF':f'{tf}m',**{f'RSI{n}':value(b,f'ctx_symbol_rsi{n}_{tf}m','num') for n in (6,9,14,21)},'BTC retorno móvil':value(b,f'ctx_btc_rolling_return_{tf}m','pct'),'Breadth calendario':value(b,f'ctx_market_breadth_{tf}m','distance'),'Cobertura':value(b,f'market_coverage_{tf}m','distance')} for tf in (5,15,30,60,240)])
            st.dataframe(mtf,hide_index=True,use_container_width=True)
            if 'evo_btc_return_15m_lag0m' in b:
                tf=st.selectbox('Ventana móvil', [5,15,30,60],index=1,key=key+'_evo')
                df=pd.DataFrame([{'Minutos respecto de señal':-lag,'BTC retorno %':pd.to_numeric(b.get(f'evo_btc_return_{tf}m_lag{lag}m'),errors='coerce'),'Breadth %':pd.to_numeric(b.get(f'evo_breadth_{tf}m_lag{lag}m'),errors='coerce'),'Mediana mercado %':pd.to_numeric(b.get(f'evo_median_return_{tf}m_lag{lag}m'),errors='coerce'),'Cobertura %':pd.to_numeric(b.get(f'evo_coverage_{tf}m_lag{lag}m'),errors='coerce')} for lag in (60,30,15,5,0)]).set_index('Minutos respecto de señal')
                st.line_chart(df[['BTC retorno %','Mediana mercado %']]);st.line_chart(df[['Breadth %']]);st.dataframe(df,use_container_width=True)
    with tabs[2]:
        if b is None: st.caption('Sin estructura histórica compatible.')
        else:
            models=[(f'{tf}m · proxy',f'str_proxy_{tf}m') for tf in (3,5,15,60,240)] + [('30m · HLL niveles','str_hll_30m'),('30m · HLL zonas','hllx')]
            st.dataframe(pd.DataFrame([{'Modelo':name,'Room favorable':value(b,p+'_room_fav_pct','distance'),'Room adverso':value(b,p+'_room_adv_pct','distance')} for name,p in models]),hide_index=True,use_container_width=True)
            st.caption('Los proxies no son HLL nativo. Room desconocido no equivale a cero ni espacio ilimitado. La zona cercana es geométrica, no soporte validado.')
    with tabs[3]:
        st.caption('Información posterior, separada de PRE. No se hereda el estado de ejecución de otra cartera.')
        if st.checkbox('Mostrar resultado POST',False,key=key+'_outcome'):
            if trade is not None:
                st.dataframe(pd.DataFrame([(label,value(trade,field,fmt)) for label,field,fmt in [('Decisión','decision','text'),('Salida','resultado','text'),('Retorno neto','neto_pct','pct'),('Entrada','entry_price','price'),('Salida precio','exit_price','price'),('Coste','coste_pct','pct')]],columns=['Variable','Valor']),hide_index=True,use_container_width=True)
                st.caption('La decisión y el resultado pertenecen a la simulación seleccionada. Una señal omitida conserva sólo un retorno hipotético.')
            else:
                st.dataframe(pd.DataFrame([(label,value(row,f'{field}_{h}','pct')) for label,field in [('MFE','mfe'),('MAE','mae'),('Retorno','return')]],columns=['Variable','Valor']),hide_index=True,use_container_width=True)
                st.caption(f'Excursiones del catálogo V1.6 a {h} min; no representan fills ni retorno neto de una cuenta.')
    with tabs[4]:
        from dashboard.views.quant_features_cvd_volume_v168c3_view import render as render_dynamics
        render_dynamics(root,run,row,key)
    if layout == 'Resumen + gráfico': st.markdown('### Gráfico técnico original')
    return layout != 'Sólo resumen'
