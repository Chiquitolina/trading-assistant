"""Read-only audit: V3.4.1 live/research watermarks and persisted POST states.
No Redis mutation, no historical repair, no order execution.
"""
import argparse
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from engine.live.data.rsi_market_core import TF_MS, PREFIX
from engine.live.data.rsi_market_registry import registry_path
from engine.live.data.redis_market_data_protocol import STATUS_KEY, HEARTBEAT_KEY, REPLAY_CLOCK_KEY
from engine.live.data.rsi_market_service import PERF_PREFIX, ROOT


def persisted_states(path):
    path=Path(path)
    if not path.is_file(): return {'phase':'MISSING'}
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as c:
        c.execute('PRAGMA query_only=ON')
        tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'events' not in tables: return {'phase':'NO_EVENTS_TABLE'}
        counts={tf:{} for tf in TF_MS}
        if 'post_tracking' in tables:
            sql="SELECT e.tf,COALESCE(t.state,'NO_TRACKING'),COUNT(*) FROM events e LEFT JOIN post_tracking t ON t.event_id=e.event_id GROUP BY e.tf,COALESCE(t.state,'NO_TRACKING')"
        else: sql="SELECT tf,'NO_TRACKING',COUNT(*) FROM events GROUP BY tf"
        for tf,state,n in c.execute(sql): counts.setdefault(tf,{})[state]=n
        return {'phase':'OK','by_tf':counts}


def inspect(client,path,now_ms=None):
    now_ms=int(time.time()*1000) if now_ms is None else now_ms
    keys=[STATUS_KEY,HEARTBEAT_KEY,REPLAY_CLOCK_KEY,PREFIX+':status',PERF_PREFIX+':health']
    keys += [f'{PERF_PREFIX}:{lane}:{tf}' for tf in TF_MS for lane in ('live','research','recovery')]
    raw=client.mget(keys); producer=json.loads(raw[0]) if raw[0] else {}; worker=json.loads(raw[3]) if raw[3] else {}; health=json.loads(raw[4]) if raw[4] else {}
    rows=[]
    for i,tf in enumerate(TF_MS):
        live=json.loads(raw[5+3*i]) if raw[5+3*i] else {}; research=json.loads(raw[6+3*i]) if raw[6+3*i] else {}
        recovery=json.loads(raw[7+3*i]) if raw[7+3*i] else None
        l=live.get('close_ms'); r=research.get('close_ms')
        match=bool(live and research and live.get('run_id')==research.get('run_id') and live.get('job_seq')==research.get('job_seq'))
        rows.append(dict(tf=tf,live=live or None,research=research or None,previous_run_warning=recovery,live_age_ms=now_ms-l if l is not None else None,live_research_close_gap_ms=l-r if l is not None and r is not None else None,matching_job=match if live.get('job_seq') is not None else None,current_source=bool(live and live.get('source_id')==producer.get('service_id')),current_run=bool(live and health and live.get('run_id')==health.get('run_id'))))
    try: persisted=persisted_states(path)
    except (sqlite3.Error,OSError) as exc: persisted={'phase':'ERROR','error':str(exc)}
    return dict(observed_ms=now_ms,producer_phase=producer.get('phase'),producer_heartbeat=bool(raw[1]),replay=bool(raw[2]),worker=worker or None,health=health or None,timeframes=rows,persisted_post=persisted)


def main():
    from dotenv import load_dotenv
    import redis
    load_dotenv(ROOT/'.env')
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--registry',default=str(registry_path())); args=parser.parse_args()
    client=redis.Redis(host=os.getenv('REDIS_HOST','127.0.0.1'),port=int(os.getenv('REDIS_PORT','6379')),db=int(os.getenv('REDIS_DB','0')),decode_responses=True,socket_timeout=5,socket_connect_timeout=3)
    print(json.dumps(inspect(client,args.registry),ensure_ascii=False,indent=2))

if __name__=='__main__': main()
