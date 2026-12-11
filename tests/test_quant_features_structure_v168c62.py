import unittest
import numpy as np
import pandas as pd
from engine.live.data.quant_features_structure_v168c62 import (M,scan_level,pre_arrays,compression_type,outcome,rolling_return,attach_room,CONTACT_COLS,POST_COLS,summarize)
from dashboard.views.quant_features_structure_v168c62_view import chart


def fixture():
    # Repeated approaches to a resistance, from below, shrinking excursions.
    p=[95.]*40+[99,100,96,94,97,99,100,97,96,98,99,100,98,97.5,99,100,99,98.5,99,100]+[101.]*65
    c=np.array(p,float);g=np.column_stack([c,c+.1,c-.1,c,np.ones(len(c)),np.ones(len(c))*100,np.zeros(len(c))]);lv=dict(method='INDEPENDENT',level_tf=5,level_id='x',origin='HIGH',known_ms=40*M,pivot1_ms=20*M,pivot2_ms=30*M,low=99.9,high=100.1,center=100.,atr_birth=1.,last_ms=len(g)*M)
    return g,lv


class Structure(unittest.TestCase):
    def test_compression(self):
        self.assertEqual(compression_type([6,4,2]),'COMPRESSION');self.assertEqual(compression_type([1,2,3]),'EXPANSION');self.assertEqual(compression_type([2,2,2]),'MIXED');self.assertEqual(compression_type([3,2]),'INSUFFICIENT')
    def test_contacts_and_prefix(self):
        g,l=fixture();q=scan_level(g,0,l,pre_arrays(g),0,65*M,len(g)*M);self.assertGreaterEqual(len(q),4);self.assertEqual(q[3]['compression'],'COMPRESSION');self.assertTrue(all(x['close_ms']>l['known_ms'] for x in q))
        k=q[3]['close_ms']//M;prefix=g[:k];r=scan_level(prefix,0,l,pre_arrays(prefix),0,65*M,k*M);self.assertEqual(r[-1]['excursion_pct'],q[3]['excursion_pct']);self.assertEqual(r[-1]['compression'],q[3]['compression']);self.assertEqual(r[-1]['contact_number'],4)
    def test_gap_no_bridge(self):
        g,l=fixture();g[48]=np.nan;q=scan_level(g,0,l,pre_arrays(g),0,65*M,len(g)*M);self.assertTrue(all(v['close_ms']<=48*M for v in q))
    def test_expiry(self):
        g,l=fixture();l['last_ms']=42*M;q=scan_level(g,0,l,pre_arrays(g),0,65*M,len(g)*M);self.assertTrue(all(v['close_ms']<=42*M for v in q))
    def test_return_gap(self):
        a=rolling_return([1,2,np.nan,3,4,5],2);self.assertTrue(np.isnan(a[3:5]).all());self.assertAlmostEqual(a[-1],100*(5/3-1))
    def test_post_separation_and_censor(self):
        g,l=fixture();q=scan_level(g,0,l,pre_arrays(g),0,65*M,len(g)*M);r=q[3]|{'event_id':'a'};t=r['close_ms'];v=outcome(g,0,r,5,len(g)*M);self.assertEqual(v['status'],'OK');self.assertEqual(outcome(g,0,r,5,t+4*M)['status'],'CENSORED');i=t//M;self.assertAlmostEqual(v['break_net_pct'],100*(g[i+4,3]/g[i,0]-1)-.05*(1+g[i+4,3]/g[i,0]));g[i+1]=np.nan;self.assertEqual(outcome(g,0,r,5,len(g)*M)['status'],'CENSORED')
    def test_room_asof(self):
        g,l=fixture();r={'close_ms':50*M,'price':100.,'approach':'RESISTANCE','level_id':'x'};attach_room([r],[l|{'level_id':'y','low':101.,'known_ms':51*M},l|{'level_id':'z','low':104.,'known_ms':49*M}]);self.assertEqual(r['room_pct'],4.)
    def test_empty_tables(self):
        s,d=summarize(pd.DataFrame(columns=CONTACT_COLS),pd.DataFrame(columns=POST_COLS));self.assertIn('break_net_mean',s);self.assertIn('day',d)
    def test_chart(self):
        g,l=fixture();q=scan_level(g,0,l,pre_arrays(g),0,65*M,len(g)*M);r=pd.Series(q[3]);fig=chart(g,0,r,pd.DataFrame([l]),1,60,15,False);self.assertGreater(len(fig.data),3);self.assertLessEqual(pd.Timestamp(fig.layout.xaxis.range[1]).value//1000000,r.close_ms)

if __name__=='__main__':unittest.main()
