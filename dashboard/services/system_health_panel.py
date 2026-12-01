"""Read-only connectivity panel; operational intent is explicit, not inferred from PM2."""
import json
import time
from engine.live.data.market_data_watchdog import PREFIX, WATCH_KEY, SYMBOLS, age, decode, pm2_list, target

# Deployment policy for this VPS, deliberately not inferred from missing heartbeat.
MICRO_FLOW_EXPECTED = False
REACTION_EXPECTED = False
TFS = ('1m', '5m', '15m', '30m', '1h', '4h')
TF_SECONDS = dict(zip(TFS, (60, 300, 900, 1800, 3600, 14400)))


def read_health(client):
    keys = [PREFIX+k for k in ('status', 'heartbeat', 'producer-lock', 'replay-clock')]
    keys += [PREFIX+'last-closed:'+s+':1m' for s in SYMBOLS]
    keys += [WATCH_KEY, 'rsi-market:v343:health']
    keys += [f'rsi-market:v341:{kind}:{tf}' for tf in TFS for kind in ('live','research')]
    p = client.pipeline(transaction=True)
    p.mget(keys)
    p.ttl(PREFIX+'heartbeat')
    values, ttl = p.execute()
    raw = dict(zip(keys, values))
    return raw, ttl


def summary(raw, ttl, now):
    def get(key):
        return decode(raw.get(key))
    s, hb = get(PREFIX+'status'), get(PREFIX+'heartbeat')
    owner = s.get('service_id')
    a = age(now, s.get('updated_at'))
    h = age(now, hb.get('timestamp'))
    alive = ttl > 0 and a is not None and a <= 25 and h is not None and h <= 20 and bool(owner) and hb.get('service_id') == owner == raw.get(PREFIX+'producer-lock')
    replay = raw.get(PREFIX+'replay-clock') is not None
    ready = alive and s.get('phase') == 'READY' and s.get('running') and s.get('core_ws_connected') and not s.get('bootstrap_buffering')
    sentinel = {sym: age(now,get(PREFIX+'last-closed:'+sym+':1m').get('close_timestamp')) for sym in SYMBOLS}
    candle_ok = all(v is not None and v <= 150 for v in sentinel.values())
    w, r = get(WATCH_KEY), get('rsi-market:v343:health')
    wa, ra = age(now,w.get('updated_ms')), age(now,r.get('updated_ms'))
    watchdog = w.get('state','UNKNOWN') if wa is not None and wa <= 35 else 'UNKNOWN'
    if watchdog not in ('ONLINE','RECOVERING','DEGRADED','PAUSED','UNKNOWN'): watchdog='UNKNOWN'
    if watchdog == 'ONLINE' and w.get('service_id') != owner: watchdog='UNKNOWN'
    current = ra is not None and ra <= 45 and r.get('phase') == 'RUNNING' and bool(owner) and r.get('source_id') == owner and ready and not replay
    rows = []
    for tf in TFS:
        live, research = (get(f'rsi-market:v341:{kind}:{tf}') for kind in ('live','research'))
        ca = age(now,live.get('close_ms'))
        valid = current and live.get('run_id') == r.get('run_id') and live.get('source_id') == owner and ca is not None and ca <= TF_SECONDS[tf]+90 and live.get('received') == live.get('expected') == s.get('symbols')
        matched = valid and all(research.get(k) == live.get(k) for k in ('run_id','source_id','close_ms','job_seq'))
        stage = research.get('stages') or {}
        rows.append({'TF':tf,'Live':'OK' if valid else 'NO VERIFICADO','Cobertura':f"{live.get('received','—')}/{live.get('expected','—')}",
                     'Lag ms':live.get('lag_ms') if valid else None,'Research':research.get('phase','UNKNOWN') if matched else 'PENDIENTE / NO VERIFICADO',
                     'Structures':stage.get('structures','UNKNOWN') if matched else '—', 'Omitidos (run)':live.get('skipped_boundaries_total') if valid else None})
    return dict(producer=s, heartbeat=alive, ready=ready, replay=replay, candle_ok=candle_ok, sentinel=sentinel,
                watchdog=watchdog, watchdog_data=w, watchdog_age=wa, rsi=r, rsi_current=current, rows=rows, ttl=ttl)


def render(client, render_state, engine_online, strategy_online):
    import streamlit as st
    st.markdown('#### 🔌 Conectividad')
    try:
        raw, ttl = read_health(client)
        d = summary(raw, ttl, int(time.time()*1000))
    except Exception as exc:
        st.warning('Salud Redis no verificable: '+type(exc).__name__)
        return
    try:
        procs = pm2_list()
        p = target(procs)
        pm = 'ONLINE' if p and p['status']=='online' and p['valid'] else 'OFFLINE' if p and p['status'] in ('stopped','errored') else 'UNKNOWN'
        proc_known = True
    except Exception:
        procs, p, pm, proc_known = [], None, 'UNKNOWN', False
    s, r, w = d['producer'], d['rsi'], d['watchdog_data']
    state = 'PAUSED' if d['replay'] else 'ONLINE' if d['ready'] and d['candle_ok'] else 'DEGRADED' if d['ready'] else 'RECOVERING' if d['heartbeat'] else 'OFFLINE'
    items = [('ENGINE','ONLINE' if engine_online else 'OFFLINE'),('Market Data',state),('PM2 productor',pm),('Core Kline WS','ONLINE' if d['heartbeat'] and s.get('core_ws_connected') else 'RECOVERING' if d['heartbeat'] else 'OFFLINE'),
             ('Redis heartbeat','ONLINE' if d['heartbeat'] else 'OFFLINE'),('Cierres 1m (3 testigos)','ONLINE' if d['ready'] and d['candle_ok'] else 'DEGRADED' if d['ready'] else 'UNKNOWN'),
             ('Strategy feed','ONLINE' if strategy_online else 'OFFLINE'),('Watchdog',d['watchdog'])]
    for i in range(0,len(items),4):
        for col,(label,value) in zip(st.columns(4),items[i:i+4]):
            with col: render_state(label,value)
    st.caption(f"Productor: {s.get('phase','UNKNOWN')} · históricos {s.get('histories_loaded','—')}/{(s.get('symbols') or 0)*len(s.get('timeframes') or [])} · TTL {d['ttl']}s · reinicios PM2: {p.get('restarts') if p else '—'}")
    st.caption('Cierres testigo (edad): '+ ' · '.join(f'{k}: {v:.1f}s' if v is not None else f'{k}: sin dato' for k,v in d['sentinel'].items()))
    if d['watchdog_age'] is not None and d['watchdog_age'] <= 35:
        st.caption(f"Watchdog: {'AUTO' if w.get('auto_restart') else 'OBSERVE'} · {w.get('reason','UNKNOWN')} · intentos última hora: {w.get('restarts_last_hour','—')} · mantenimiento: {bool(w.get('maintenance'))}")
    st.markdown('##### RSI Market Lab V3.4.3')
    scanner = 'ONLINE' if d['rsi_current'] and d['rows'][0]['Live']=='OK' else 'DEGRADED' if d['rsi_current'] else 'UNKNOWN'
    research = 'UNKNOWN'
    if d['rsi_current']:
        research = 'DEGRADED' if r.get('research_stalled') or any(x['Research']=='ERROR' for x in d['rows']) else 'ONLINE' if all(x['Research']=='OK' for x in d['rows']) else 'RECOVERING'
    structures = 'DEGRADED' if any(x['Structures']=='ERROR' for x in d['rows']) else 'ONLINE' if all(x['Structures']=='OK' for x in d['rows']) else 'UNKNOWN'
    for col,(label,value) in zip(st.columns(3), [('RSI live 1m',scanner),('Research',research),('Structures',structures)]):
        with col: render_state(label,value)
    st.caption(f"Cola: {r.get('queue_depth','—')}/{r.get('queue_capacity','—')} · finalizados: {r.get('finished','—')} · fallidos del run: {r.get('failed','—')}")
    with st.expander('Salud por timeframe',expanded=False):
        st.dataframe(d['rows'],hide_index=True,use_container_width=True)
    with st.expander('Módulos retirados / opcionales',expanded=False):
        for label, prefix, expected in [('Micro Flow','micro-flow',MICRO_FLOW_EXPECTED),('Reaction Lab','reaction-lab-',REACTION_EXPECTED)]:
            matching=[x for x in procs if str(x.get('name','')).startswith(prefix)]
            active=[x for x in matching if (x.get('pm2_env') or {}).get('status')=='online']
            inline = label=='Micro Flow' and bool(s.get('micro_flow_inline_enabled'))
            value='UNKNOWN' if not proc_known else 'DEGRADED' if not expected and (active or inline) else 'DISABLED' if not expected else 'ONLINE' if active or inline else 'OFFLINE'
            render_state(label,value)
            st.caption(f'PM2 activos: {len(active)}/{len(matching)} · esperado: {expected}')
        if proc_known:
            pre=[x['name'] for x in procs if str(x.get('name','')).startswith('pre-react-') and (x.get('pm2_env') or {}).get('status')=='online']
            if pre: st.caption('Pre-react aún activos (dependencias por verificar): '+', '.join(pre))
