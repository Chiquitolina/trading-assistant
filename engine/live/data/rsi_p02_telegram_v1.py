"""Read-only P02 registry -> Telegram. No trading or RSI worker changes."""
import argparse
import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[3]
REGISTRY = ROOT / 'reports/rsi_pump_p02_v2/events.sqlite3'
STATE = ROOT / 'reports/rsi_pump_p02_v2/telegram_v1.sqlite3'
CONFIG = Path.home() / '.config/quant-system/p02-telegram.json'
STEP = 60_000
STAGES = ('FORMATION', 'CONFIRM_1', 'CONFIRM_2')
LOG = logging.getLogger('p02-telegram')


def now_ms():
    return time.time_ns() // 1_000_000


def connect(path):
    c = sqlite3.connect(path, timeout=2)
    c.row_factory = sqlite3.Row
    return c


def setup(path, now):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as c, c:
        c.execute('PRAGMA journal_mode=WAL')
        c.execute('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY,value INTEGER NOT NULL)')
        c.execute('INSERT OR IGNORE INTO meta VALUES (?,?)', ('activation_ms', now))
        c.execute('''CREATE TABLE IF NOT EXISTS deliveries(event_id TEXT NOT NULL, stage TEXT NOT NULL,
          close_ms INTEGER NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL,
          next_ms INTEGER NOT NULL, updated_ms INTEGER NOT NULL, message_id INTEGER,
          PRIMARY KEY(event_id,stage))''')
        return c.execute("SELECT value FROM meta WHERE key='activation_ms'").fetchone()[0]


def stage_times(event, bars):
    """Same first-two-close rule as registry V2 transitions. No recovered confirmations."""
    yield 'FORMATION', event['close_ms']
    for i, b in enumerate(bars[:2], 1):
        if b['timestamp'] != event['close_ms'] + i*STEP or b['high'] >= event['h2_price']:
            break
        if b.get('origin') != 'CAPTURED_CLOSE' or b.get('observed_close_ms') != b['timestamp']:
            break
        yield f'CONFIRM_{i}', b['timestamp']


def candidates(registry, now, activation, max_age_ms, stages):
    if not Path(registry).is_file():
        raise FileNotFoundError('P02 registry not created')
    out = []
    with closing(sqlite3.connect(Path(registry).resolve().as_uri()+'?mode=ro', uri=True, timeout=2)) as c:
        c.row_factory = sqlite3.Row
        c.execute('BEGIN')  # consistent read across event and post tables
        rows = c.execute('SELECT event_id, payload, state FROM events WHERE close_ms>=? AND close_ms<=? ORDER BY close_ms,event_id', (now-max_age_ms-2*STEP,now)).fetchall()
        for row in rows:
            e = json.loads(row['payload'])
            if e.get('origin') != 'LIVE_PUBLISHED' or e.get('profile') != 'P02' or e.get('stage') != 'FORMATION' or e.get('tf') != 1:
                continue
            if not e['close_ms'] <= e['published_ms'] < e['close_ms']+STEP or e['published_ms'] > now:
                continue
            bars = [json.loads(b[0]) for b in c.execute('SELECT payload FROM post WHERE event_id=? ORDER BY close_ms LIMIT 2',(row['event_id'],))]
            for stage, t in stage_times(e, bars):
                if stage not in stages or not activation <= t <= now or now-t > max_age_ms:
                    continue
                if stage != 'FORMATION' and row['state'] == 'INCOMPLETE':
                    continue
                out.append((e,stage,t))
    return sorted(out,key=lambda v:(v[2],v[0]['event_id'],STAGES.index(v[1])))


def message(e, stage, t, now):
    label={'FORMATION':'FORMACIÓN · provisional','CONFIRM_1':'CONFIRM_1 · 1 cierre sin superar H2','CONFIRM_2':'CONFIRM_2 · 2 cierres sin superar H2'}[stage]
    date=datetime.fromtimestamp(t/1000,timezone.utc).strftime('%d/%m %H:%M:%S UTC')
    symbol=e['symbol']
    if not re.fullmatch(r'[A-Z0-9]{2,30}',symbol): raise ValueError('invalid symbol')
    return (f'P02 SHORT · {symbol} · 1m\n{label}\n'
            f'Cierre: {date}\nPump: {e["pump_pct"]:.2f}% · HH: {e["extension_pct"]:.2f}%\n'
            f'RSI6: {e["h1_rsi"]:.2f} → {e["h2_rsi"]:.2f} · Δ {e["delta_rsi"]:.2f}\n'
            f'H2: {e["h2_price"]:.10g} · Separación: {e["gap_bars"]} velas\n'
            f'Edad al enviar: {(now-t)/1000:.1f}s\n'
            f'https://www.binance.com/en/futures/{symbol}\n'
            'Alerta experimental; no es una orden ni confirma un giro del precio.')


def load_config(path):
    p=Path(path)
    if p.stat().st_mode & 0o077:
        raise ValueError('config must be chmod 600')
    data=json.loads(p.read_text())
    token=str(data.get('token','')); chat=str(data.get('chat_id',''))
    if not re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]+', token) or not re.fullmatch(r'-?[0-9]+',chat):
        raise ValueError('invalid Telegram credentials')
    stages=data.get('stages',['FORMATION','CONFIRM_1'])
    if not isinstance(stages,list) or not stages or not set(stages)<=set(STAGES): raise ValueError('invalid stages')
    return token,chat,tuple(stages)


def telegram(token, chat, text):
    """Return delivery disposition. Ambiguous response must never auto-retry."""
    body=urlencode({'chat_id':chat,'text':text,'disable_web_page_preview':'true'}).encode()
    req=Request('https://api.telegram.org/bot'+token+'/sendMessage',data=body,method='POST')
    try:
        with urlopen(req,timeout=8) as response:
            data=json.loads(response.read(65536))
        if data.get('ok') is True and isinstance(data.get('result',{}).get('message_id'),int):
            return 'SENT', data['result']['message_id']
        return 'UNCERTAIN', None
    except HTTPError as exc:
        if exc.code == 429:
            try: delay=int(json.loads(exc.read(65536))['parameters']['retry_after'])
            except Exception: delay=30
            return 'RETRY', max(1,min(600,delay))
        if 400 <= exc.code < 500: return 'REJECTED', None
        return 'UNCERTAIN', None
    except Exception:
        # Never log the request URL or exception text: URL contains bot token.
        return 'UNCERTAIN', None


def deliver(state, item, now, max_age_ms, sender):
    e,stage,t=item
    key=(e['event_id'],stage)
    if not 0<=now-t<=max_age_ms: return 'STALE'
    text=message(e,stage,t,now)
    with closing(connect(state)) as c:
        with c:
            c.execute('BEGIN IMMEDIATE')
            old=c.execute('SELECT status,attempts,next_ms FROM deliveries WHERE event_id=? AND stage=?',key).fetchone()
            if old and (old['status']!='RETRY' or old['next_ms']>now or old['attempts']>=3): return 'SKIP'
            if not old:
                c.execute('INSERT INTO deliveries VALUES (?,?,?,?,?,?,?,?)',(*key,t,'SENDING',1,0,now,None))
            else:
                c.execute("UPDATE deliveries SET status='SENDING',attempts=attempts+1,updated_ms=? WHERE event_id=? AND stage=?",(now,*key))
        # Commit claim before network call. Crash/unknown outcome stays SENDING,
        # never automatically resent. Only definitive 429 can retry.
        status,value=sender(text)
        done=now_ms()
        with c:
            c.execute('UPDATE deliveries SET status=?, next_ms=?, updated_ms=?, message_id=? WHERE event_id=? AND stage=?',
                      (status,done+value*1000 if status=='RETRY' else 0,done,value if status=='SENT' else None,*key))
    return status


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--registry',type=Path,default=REGISTRY)
    ap.add_argument('--state',type=Path,default=STATE)
    ap.add_argument('--config',type=Path,default=CONFIG)
    ap.add_argument('--poll',type=float,default=1.0)
    ap.add_argument('--max-age',type=int,default=60,help='maximum alert age in seconds')
    ap.add_argument('--test',action='store_true',help='send one clearly labeled test message and exit')
    ap.add_argument('--status',action='store_true',help='show local delivery counts only')
    args=ap.parse_args()
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    if args.status:
        if not args.state.is_file(): print('No delivery database yet');return
        with closing(sqlite3.connect(args.state.resolve().as_uri()+'?mode=ro',uri=True)) as c:
            print(json.dumps(dict(c.execute('SELECT status,count(*) FROM deliveries GROUP BY status').fetchall()),indent=2))
        return
    if not 0.25<=args.poll<=30 or not 10<=args.max_age<=300: ap.error('invalid polling or max-age')
    try: token,chat,stages=load_config(args.config)
    except (OSError,ValueError,TypeError): ap.error('missing/invalid private config; see README (no credential values logged)')
    sender=lambda text:telegram(token,chat,text)
    if args.test:
        result,_=sender('P02 Telegram · prueba de conexión (no es una señal).')
        print(result)
        if result!='SENT': raise SystemExit(1)
        return
    if args.state.resolve()==args.registry.resolve(): ap.error('state and registry must be different files')
    activation=setup(args.state,now_ms())
    LOG.info('P02 notifier started; stages=%s max_age_s=%s',','.join(stages),args.max_age)
    last_error=0
    while True:
        try:
            for item in candidates(args.registry,now_ms(),activation,args.max_age*1000,stages):
                status=deliver(args.state,item,now_ms(),args.max_age*1000,sender)
                if status not in ('SKIP','STALE'): LOG.info('%s %s %s',item[0]['symbol'],item[1],status)
        except Exception as exc:
            if time.monotonic()-last_error>30:
                LOG.warning('notifier cycle failed: %s',type(exc).__name__);last_error=time.monotonic()
        time.sleep(args.poll)


if __name__=='__main__': main()
