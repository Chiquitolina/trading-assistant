import unittest
from copy import deepcopy
from engine.live.data.rsi_market_exhaustion import detect_series
from engine.live.data.rsi_market_registry import evidence_for
from engine.live.data.rsi_market_quality import quality, rsi_pivots, relation
from dashboard.views.rsi_market_quality_chart import figure
from test_rsi_market_exhaustion_v3 import fixture
from test_rsi_market_v1 import STEP


def sample(upper=True,plateau=False):
    peaks=([(90,90,103),(100,89,105),(110,90,107)] if plateau else [(90,91,103),(102,82,106)]) if upper else ([(90,10,97),(100,11,95),(110,10,93)] if plateau else [(90,8,97),(102,18,94)])
    bars,rsi=fixture(peaks,upper)
    # Put price high one candle later to exercise true independent timestamps.
    if upper:
        i=peaks[-1][0]; bars[i+1]['high']=bars[i]['high']+1
    e=detect_series('BTCUSDT','1m',6,bars,rsi)[0]
    return e,evidence_for(e,bars,rsi),[dict(b,rsi=r) for b,r in zip(bars,rsi)]

class QualityTests(unittest.TestCase):
    def test_bearish_labels_and_offset(self):
        e,b,_=sample(); a=quality(e,b)
        self.assertEqual(a['contacts'][-1]['price_label'],'HH'); self.assertEqual(a['contacts'][-1]['rsi_label'],'LH')
        self.assertEqual(a['contacts'][-1]['offset_bars'],1); self.assertEqual(a['summary']['span_bars'],12)
        self.assertEqual(a['summary']['anchor_rsi_max_error'],0); self.assertTrue(a['summary']['all_price_anchors_match'])
        self.assertEqual(a['segments'][0]['retracement_rsi'],32)
    def test_bullish_labels(self):
        e,b,_=sample(False); a=quality(e,b)
        self.assertEqual(a['contacts'][-1]['price_label'],'LL'); self.assertEqual(a['contacts'][-1]['rsi_label'],'HL')
        self.assertEqual(a['segments'][0]['retracement_rsi'],32)
    def test_ties_and_plateau(self):
        self.assertEqual(relation(90,90,True),'EH'); self.assertEqual(relation(10,10,False),'EL')
        e,b,_=sample(True,True); a=quality(e,b)
        self.assertEqual(a['summary']['rsi_range'],1); self.assertEqual(len(a['segments']),2)
        f,_=figure(e,b,15,85); self.assertTrue(any(s.type=='rect' and s.y0==89 and s.y1==90 for s in f.layout.shapes))
    def test_future_cannot_change_pre(self):
        e,b,full=sample(); a=quality(e,b); changed=deepcopy(full)
        for bar in changed:
            if bar['timestamp']+STEP>e['confirmed_ms']: bar.update(high=10000,rsi=100)
        self.assertEqual(quality(e,full),quality(e,changed))
        self.assertTrue(all(p['confirmed_ms']<=e['confirmed_ms'] for p in rsi_pivots(e,changed)))
        self.assertEqual(a['segments'],quality(e,changed)['segments'])
    def test_gap_rejected(self):
        e,b,_=sample()
        with self.assertRaises(ValueError): quality(e,b[:4]+b[5:])
    def test_provisional_mismatch_reported(self):
        e,b,_=sample(); b=deepcopy(b); t=e['anchors'][0]['rsi_close_ms']
        next(x for x in b if x['timestamp']+STEP==t)['rsi']-=1
        self.assertEqual(quality(e,b)['summary']['anchor_rsi_max_error'],1)
    def test_thresholds_not_geometry(self):
        e,b,_=sample(); a=quality(e,b,15,85); z=quality(e,b,15,95)
        self.assertGreater(a['summary']['extreme_bars'],z['summary']['extreme_bars']); self.assertEqual(a['contacts'],z['contacts'])
    def test_chart_pre_post_isolation(self):
        e,b,full=sample(); post=[v for v in full if v['timestamp']+STEP>e['confirmed_ms']]
        f,a=figure(e,b,15,85,post=post,post_count=0)
        g,c=figure(e,b,15,85,post=post,post_count=5,pre_count=0,anchors=False,swings=False,extend=True,confirmations=True)
        self.assertEqual(a,c); self.assertFalse(any(t.name=='Precio POST' for t in f.data)); self.assertEqual(len(next(t for t in g.data if t.name=='Precio POST').x),5)
        self.assertFalse(any(t.name.startswith('Anclajes') for t in g.data)); self.assertTrue(any(t.name.startswith('Proyección') for t in g.data))
        self.assertEqual(len(next(t for t in g.data if t.name.startswith('RSI ')).x),len(next(t for t in g.data if t.name=='Precio PRE').x))
    def test_post_gap_not_bridged(self):
        e,b,full=sample(); post=[v for v in full if v['timestamp']+STEP>e['confirmed_ms']]
        f,_=figure(e,b,15,85,post=post[:2]+post[3:],post_count=10)
        self.assertEqual(len(next(t for t in f.data if t.name=='Precio POST').x),2)
    def test_visual_controls_do_not_change_evidence(self):
        e,b,_=sample(); orig=deepcopy((e,b)); f,_=figure(e,b,15,85,pre_count=0,extend=True,confirmations=True)
        self.assertEqual((e,b),orig); self.assertTrue(any(t.name=='Anclajes originales RSI' for t in f.data))
        self.assertGreater(len(f.to_json()),100)
