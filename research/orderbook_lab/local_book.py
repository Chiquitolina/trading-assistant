from decimal import Decimal as D
class Gap(Exception): pass
class Book:
    def __init__(self,snapshot):
        self.b={D(p):D(q) for p,q in snapshot['bids'] if D(q)>0}; self.a={D(p):D(q) for p,q in snapshot['asks'] if D(q)>0}; self.last=snapshot['lastUpdateId']; self.ready=False
    def apply(self,e):
        if not self.ready:
            if e['u']<self.last:return False
            if not e['U']<=self.last<=e['u']:raise Gap('snapshot bridge')
        elif e['pu']!=self.last:raise Gap('sequence gap')
        for side,key in [(self.b,'b'),(self.a,'a')]:
            for p,q in e[key]:
                p,q=D(p),D(q)
                if q:side[p]=q
                else:side.pop(p,None)
        self.last=e['u'];self.ready=True
        if not self.b or not self.a or max(self.b)>=min(self.a):raise Gap('invalid book')
        return True
    def features(self):
        b=sorted(self.b.items(),reverse=True);a=sorted(self.a.items());bp,bq=b[0];ap,aq=a[0];mid=(bp+ap)/2
        r=dict(bid=float(bp),ask=float(ap),mid=float(mid),spread_bps=float((ap-bp)/mid*10000),microprice=float((ap*bq+bp*aq)/(bq+aq)))
        for n in (5,10,20,50):
            x=sum(q for p,q in b[:n]);y=sum(q for p,q in a[:n]);r.update({f'bid_{n}':float(x),f'ask_{n}':float(y),f'obi_{n}':float((x-y)/(x+y)) if len(b)>=n and len(a)>=n else None})
        return r
