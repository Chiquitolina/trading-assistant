"""Independent, conservative supervisor for the canonical market-data producer."""
import argparse
import fcntl
import json
import logging
import os
from pathlib import Path
import subprocess
import time

LOG = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
PREFIX = 'market-data:v1:'
WATCH_KEY = PREFIX + 'watchdog:status'
SYMBOLS = ('BTCUSDT', 'BNBUSDT', 'SOLUSDT')
NAME = 'market-data-test'
INTERVAL = 10
GRACE = 120
STALE = 150
STALL = 240
MAX_BOOT = 1800
COOLDOWN = 900
MAX_HOUR = 3


def decode(raw):
    if raw is None:
        return {}
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError('expected JSON object')
    return obj


def age(now, stamp):
    if not isinstance(stamp, (int, float)) or isinstance(stamp, bool) or stamp <= 0 or stamp > now + 5000:
        return None
    return max(0, (now - stamp) / 1000)


def pm2_list():
    result = subprocess.run(['pm2', 'jlist'], capture_output=True, text=True, timeout=8, check=True)
    rows = json.loads(result.stdout)
    if not isinstance(rows, list):
        raise ValueError('invalid PM2 list')
    return rows


def target(rows):
    matches = [p for p in rows if p.get('name') == NAME]
    if len(matches) != 1:
        return None
    p = matches[0]
    e = p.get('pm2_env') or {}
    return {'id': p.get('pm_id'), 'pid': p.get('pid'), 'uptime': e.get('pm_uptime'),
            'status': e.get('status'), 'restarts': e.get('restart_time'),
            'valid': e.get('pm_exec_path') == '/usr/bin/python3' and
            e.get('pm_cwd') == str(ROOT) and
            e.get('args') == ['-u', '-m', 'engine.live.data.market_data_service']}


def snapshot(client):
    keys = [PREFIX + k for k in ('status', 'heartbeat', 'producer-lock', 'replay-clock')]
    keys += [PREFIX + 'last-closed:' + s + ':1m' for s in SYMBOLS]
    p = client.pipeline(transaction=True)
    p.mget(keys)
    p.ttl(PREFIX + 'heartbeat')
    values, ttl = p.execute()
    status, hb = map(decode, values[:2])
    candles = {s: decode(v) for s, v in zip(SYMBOLS, values[4:])}
    return dict(status=status, heartbeat=hb, lock=values[2], replay=values[3] is not None,
                ttl=ttl, candles=candles)


class Policy:
    def __init__(self):
        self.identity = None
        self.phase = None
        self.phase_since = 0
        self.progress_since = 0
        self.progress = -1
        self.bad = 0
        self.reason = None

    def assess(self, now, proc, snap):
        s, h = snap['status'], snap['heartbeat']
        owner = s.get('service_id')
        phase = s.get('phase', 'UNKNOWN')
        ages = {symbol: age(now, candle.get('close_timestamp')) for symbol, candle in snap['candles'].items()}
        status_age = age(now, s.get('updated_at'))
        hb_age = age(now, h.get('timestamp'))
        uptime = age(now, proc.get('uptime')) if proc else None
        healthy_hb = snap['ttl'] > 0 and hb_age is not None and hb_age <= 20 and bool(owner) and h.get('service_id') == owner and snap['lock'] == owner
        if not proc or proc.get('status') != 'online' or not proc.get('valid') or not proc.get('pid') or not isinstance(proc.get('id'), int):
            self.identity = None
            return self.result('PAUSED', 'PM2_NOT_ELIGIBLE', False, ages, status_age, hb_age, phase)
        ident = (proc['id'], proc['pid'], proc['uptime'], owner)
        if ident != self.identity or phase != self.phase:
            self.identity, self.phase = ident, phase
            self.phase_since = self.progress_since = now
            self.progress = s.get('histories_loaded', 0)
            self.bad = 0
        progress = s.get('histories_loaded', 0)
        if isinstance(progress, int) and isinstance(self.progress, int) and progress > self.progress:
            self.progress, self.progress_since = progress, now
        if snap['replay']:
            return self.result('PAUSED', 'REPLAY_ACTIVE', False, ages, status_age, hb_age, phase)
        if uptime is None or uptime < GRACE:
            return self.result('RECOVERING', 'STARTUP_GRACE', False, ages, status_age, hb_age, phase)
        if (snap['lock'] and (not owner or snap['lock'] != owner)) or (h.get('service_id') and h.get('service_id') != owner):
            return self.result('UNKNOWN', 'OWNER_MISMATCH', False, ages, status_age, hb_age, phase)
        # A valid heartbeat must belong to the current process epoch, not an old producer.
        if healthy_hb and (h['timestamp'] < proc['uptime'] or s.get('updated_at', 0) < proc['uptime']):
            return self.result('UNKNOWN', 'OLD_EPOCH', False, ages, status_age, hb_age, phase)
        if not healthy_hb or status_age is None or status_age > 25:
            return self.result('DEGRADED', 'HEARTBEAT_OR_STATUS_STALE', True, ages, status_age, hb_age, phase)
        if phase in ('CREATED', 'CONNECTING_WS', 'LOADING_HISTORY', 'CATCHING_UP', 'RECOVERING_WS'):
            elapsed = (now - self.phase_since) / 1000
            idle = (now - self.progress_since) / 1000
            if phase == 'LOADING_HISTORY':
                stuck = idle >= STALL or elapsed >= MAX_BOOT
            else:
                # Reconciliation has no reliable fine-grained progress field.
                stuck = elapsed >= (STALL if phase in ('CREATED', 'CONNECTING_WS') else MAX_BOOT)
            return self.result('DEGRADED' if stuck else 'RECOVERING', 'PHASE_STALLED' if stuck else phase, stuck, ages, status_age, hb_age, phase)
        if phase != 'READY' or not s.get('running') or not s.get('core_ws_connected') or s.get('bootstrap_buffering'):
            return self.result('DEGRADED', 'NOT_READY', True, ages, status_age, hb_age, phase)
        stale = [v is None or v > STALE for v in ages.values()]
        if all(stale):
            return self.result('DEGRADED', 'ALL_SENTINELS_STALE', True, ages, status_age, hb_age, phase)
        if any(stale):
            return self.result('DEGRADED', 'PARTIAL_SENTINELS_STALE', False, ages, status_age, hb_age, phase)
        return self.result('ONLINE', 'HEALTHY', False, ages, status_age, hb_age, phase)

    def result(self, state, reason, actionable, ages, status_age, hb_age, phase):
        if actionable:
            self.bad = self.bad + 1 if reason == self.reason else 1
        else:
            self.bad = 0
        self.reason = reason
        return dict(state=state, reason=reason, actionable=actionable, consecutive=self.bad,
                    sentinel_age_s=ages, status_age_s=status_age, heartbeat_age_s=hb_age, producer_phase=phase)


def budget(attempts, now):
    recent = [t for t in attempts if t > now - 3600]
    return len(recent) < MAX_HOUR and (not recent or now - max(recent) >= COOLDOWN)


def save_attempts(path, attempts):
    temp = path.with_suffix('.tmp')
    with temp.open('w') as f:
        json.dump(attempts, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def load_attempts(path):
    if not path.exists():
        return []
    obj = json.loads(path.read_text())
    if not isinstance(obj, list) or any(not isinstance(x, (int, float)) or not 0 < x <= time.time() + 5 for x in obj):
        raise ValueError('invalid restart history; automatic restart blocked')
    return obj


def should_restart(auto, paused, allowed, result):
    return bool(auto and not paused and allowed and result.get('actionable') and result.get('consecutive', 0) >= 3)


def restart_target(proc):
    subprocess.run(['pm2', 'restart', str(proc['id'])], capture_output=True, text=True, timeout=100, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--auto-restart', action='store_true', help='otherwise observe only')
    args = parser.parse_args()
    from dotenv import load_dotenv
    import redis
    load_dotenv(ROOT / '.env')
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    folder = ROOT / 'reports/market_data_watchdog_v1'
    folder.mkdir(parents=True, exist_ok=True)
    lock = (folder / 'watchdog.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    attempts_path = folder / 'restart_attempts.json'
    client = redis.Redis(host=os.getenv('REDIS_HOST','127.0.0.1'), port=int(os.getenv('REDIS_PORT','6379')),
                         db=int(os.getenv('REDIS_DB','0')), decode_responses=True, socket_timeout=3, socket_connect_timeout=3)
    policy = Policy()
    previous = None
    while True:
        out = dict(state='UNKNOWN', reason='OBSERVATION_FAILED', auto_restart=args.auto_restart)
        try:
            now = int(time.time()*1000)
            proc = target(pm2_list())
            snap = snapshot(client)
            out.update(policy.assess(now, proc, snap))
            out['pm2'] = proc
            out['service_id'] = snap['status'].get('service_id')
            out['heartbeat_ttl_s'] = snap['ttl']
            attempts = load_attempts(attempts_path)
            allowed = budget(attempts, now/1000)
            paused = (folder / 'PAUSE').exists()
            out.update(restarts_last_hour=sum(t > now/1000-3600 for t in attempts), budget_available=allowed, maintenance=paused,
                       last_restart_attempt_ms=int(max(attempts)*1000) if attempts else None)
            if should_restart(args.auto_restart, paused, allowed, out):
                # Re-read both systems and verify process identity + failure immediately before mutation.
                again = target(pm2_list())
                fresh = snapshot(client)
                fresh_out = policy.assess(int(time.time()*1000), again, fresh)
                if again == proc and fresh_out['actionable'] and fresh_out['reason'] == out['reason'] and fresh['status'].get('service_id') == out['service_id'] and not (folder / 'PAUSE').exists():
                    t = time.time()
                    attempts = [x for x in attempts if x > t-3600] + [t]
                    save_attempts(attempts_path, attempts)  # reserve before invoking PM2, even on failure
                    LOG.warning('restart attempt id=%s pid=%s reason=%s', proc['id'], proc['pid'], out['reason'])
                    out.update(state='RECOVERING', reason='RESTART_REQUESTED', updated_ms=int(t*1000), last_restart_attempt_ms=int(t*1000))
                    client.set(WATCH_KEY, json.dumps(out), ex=150)
                    restart_target(proc)
                    policy = Policy()
        except Exception as exc:
            policy.bad = 0
            out.update(state='UNKNOWN', reason='OBSERVATION_OR_ACTION_FAILED', error=type(exc).__name__)
            LOG.warning('watchdog error: %s', type(exc).__name__)
        out['updated_ms'] = int(time.time()*1000)
        signature = (out['state'], out['reason'])
        if signature != previous:
            LOG.info('state=%s reason=%s', *signature)
            previous = signature
        try:
            client.set(WATCH_KEY, json.dumps(out), ex=35)
        except Exception as exc:
            LOG.warning('health publish failed: %s', type(exc).__name__)
        time.sleep(INTERVAL)


if __name__ == '__main__':
    main()
