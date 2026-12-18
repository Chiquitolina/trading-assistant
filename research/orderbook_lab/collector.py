import asyncio,aiohttp,json,time,gzip,shutil,os,argparse,uuid
from pathlib import Path
from .local_book import Book,Gap
ROOT=Path(os.environ.get('ORDERBOOK_DATA','reports/orderbook_lab/BTCUSDT'))
class Store:
    def __init__(self):
        ROOT.mkdir(parents=True,exist_ok=True);self.files={};self.hour=None;self.check=0
    def write(self,kind,row):
        now=time.time();hour=time.strftime('%Y%m%d-%H',time.gmtime(now))
        if hour!=self.hour:
            self.close();self.hour=hour
        if now-self.check>10:
            if shutil.disk_usage(ROOT).free<10*1024**3 or sum(p.stat().st_size for p in ROOT.glob('*.gz'))>=2*1024**3:raise SystemExit('storage safety limit')
            self.check=now
        if kind not in self.files:self.files[kind]=gzip.open(ROOT/f'{kind}-{hour}.jsonl.gz','at',compresslevel=3)
        self.files[kind].write(json.dumps(row,separators=(',',':'))+'\n')
    def close(self):
        for f in self.files.values():f.close()
        self.files={}
    def latest(self,row):
        p=ROOT/'latest.tmp';p.write_text(json.dumps(row));p.replace(ROOT/'latest.json')
async def depth(session,s):
    while True:
        sid=uuid.uuid4().hex
        try:
            async with session.ws_connect('wss://fstream.binance.com/public/ws/btcusdt@depth@100ms',heartbeat=20,max_msg_size=4*1024**2) as ws:
                async def snap():
                    async with session.get('https://fapi.binance.com/fapi/v1/depth',params={'symbol':'BTCUSDT','limit':1000}) as r:r.raise_for_status();return await r.json()
                task=asyncio.create_task(snap());buffer=[]
                try:
                    while not task.done():
                        try:m=await ws.receive(timeout=.2)
                        except asyncio.TimeoutError:continue
                        if m.type!=aiohttp.WSMsgType.TEXT:raise Gap('socket closed')
                        buffer.append((time.time_ns(),json.loads(m.data)))
                        if len(buffer)>500:raise Gap('snapshot buffer limit')
                    snapshot=await task
                finally:
                    if not task.done():task.cancel();await asyncio.gather(task,return_exceptions=True)
                book=Book(snapshot);s.write('raw',dict(kind='snapshot',session=sid,recv_ns=time.time_ns(),data=snapshot))
                last_sample=0
                async def messages():
                    for item in buffer:yield item
                    async for m in ws:
                        if m.type!=aiohttp.WSMsgType.TEXT:raise Gap('socket closed')
                        yield time.time_ns(),json.loads(m.data)
                async for recv,e in messages():
                    s.write('raw',dict(kind='depth',session=sid,recv_ns=recv,data=e))
                    if not book.apply(e):continue
                    now=time.time_ns()
                    if now-last_sample>=100_000_000:
                        row=dict(book.features(),recv_ns=recv,available_ns=now,event_ms=e['E'],session=sid,status='live');s.write('features',row);s.latest(row);last_sample=now
                raise Gap('stream ended')
        except Exception as e:
            s.latest(dict(status='disconnected',error=str(e),available_ns=time.time_ns()));s.write('raw',dict(kind='gap',session=sid,recv_ns=time.time_ns(),error=str(e)));print('depth reconnect',repr(e),flush=True);await asyncio.sleep(3)
async def trades(session,s):
    while True:
        try:
            async with session.ws_connect('wss://fstream.binance.com/market/ws/btcusdt@aggTrade',heartbeat=20) as ws:
                last=None
                async for m in ws:
                    if m.type!=aiohttp.WSMsgType.TEXT:break
                    e=json.loads(m.data);s.write('trades',dict(recv_ns=time.time_ns(),gap=last is not None and e['a']!=last+1,data=e));last=e['a']
        except Exception as e:print('trade reconnect',repr(e),flush=True)
        s.write('trades',dict(kind='disconnect',recv_ns=time.time_ns()));await asyncio.sleep(3)
async def main():
    s=Store();s.latest(dict(status='starting',available_ns=time.time_ns()))
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:await asyncio.gather(depth(session,s),trades(session,s))
    finally:s.close()
if __name__=='__main__':asyncio.run(main())
