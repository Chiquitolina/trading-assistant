import unittest
import numpy as np
import pandas as pd
from engine.live.data.quant_features_zones_v168c624 import registry,replay,evidence,controls,control_stats,_probe,ZONE,TF,KEY
from dashboard.views.quant_features_zones_v168c624_view import zone_chart,snapshot_table
from dashboard.views.quant_features_horizontal_v168c623_view import chart
from engine.live.data.quant_features_horizontal_v168c623 import replay_level


def level(i,lo,hi,birth=TF,method='INDEPENDENT',p1=0,p2=TF):
    return dict(symbol='BTCUSDT',method=method,level_tf=30,level_id=str(i),known_ms=birth,last_ms=birth+TF*5,low=lo,high=hi,center=(lo+hi)/2,origin='LOW',pivot1_ms=p1,pivot2_ms=p2)

def arr(close):
    c=np.asarray(close,float);return np.column_stack([c,c+.2,c-.2,c,np.ones(len(c)),np.ones(len(c))])

class Zones(unittest.TestCase):
    def test_no_chain(self):
        l=pd.DataFrame([level(1,99,101),level(2,100,102,2*TF),level(3,101.5,103.5,3*TF)])
        z,m=registry(l,10*TF,4);self.assertEqual(len(z),2);self.assertEqual(m.zone_id.iloc[0],m.zone_id.iloc[1]);self.assertNotEqual(m.zone_id.iloc[0],m.zone_id.iloc[2]);self.assertEqual(z.iloc[0].center,100)
    def test_width_and_wide_seed(self):
        l=pd.DataFrame([level(1,99,101),level(2,100,102,2*TF),level(3,99,101,3*TF)])
        z,m=registry(l,10*TF,2.5);self.assertEqual(len(z),2);self.assertEqual(m.zone_id.iloc[0],m.zone_id.iloc[2]);z,m=registry(l,10*TF,1);self.assertEqual(len(z),3);self.assertTrue(z.wide_seed.all())
    def test_prefix_and_order(self):
        l=pd.DataFrame([level(1,99,101),level(2,99.5,101,2*TF),level(3,104,105,3*TF)])
        z,m=registry(l,10*TF,4);z2,m2=registry(l.sample(frac=1,random_state=1),2*TF,4);pd.testing.assert_frame_equal(m[m.joined_ms.le(2*TF)].reset_index(drop=True),m2);pd.testing.assert_frame_equal(z[z.known_ms.le(2*TF)].drop(columns='last_ms').reset_index(drop=True),z2.drop(columns='last_ms'))
    def test_pivots_unique_and_expiry_memory(self):
        l=pd.DataFrame([level(1,99,101),level(2,99.5,101,2*TF,'HLL_NATIVE'),level(3,99.5,101,3*TF,p1=TF,p2=2*TF)])
        z,m=registry(l,20*TF,4);self.assertEqual(m.new_physical_pivots.tolist(),[2,0,1]);q=evidence(m,2*TF);self.assertEqual(q.iloc[0].physical_pivots,2);self.assertEqual(evidence(m,19*TF).iloc[0].source_active,0);self.assertEqual(z.iloc[0].last_ms,20*TF)
    def test_single_replay_and_chart(self):
        a=arr([103]*20+[103,103,101,102,103,103,100,98,98,97,97,99,98,97]);e=np.arange(1,len(a)+1)*TF
        l=pd.DataFrame([level(1,99,101),level(2,99,101,2*TF)]);z,m=registry(l,int(e[-1]),4);s,v=replay(a,e,z);self.assertEqual(len(z),1);self.assertFalse(v.duplicated(['level_id','touch_ms']).any());self.assertTrue(len(v)>0)
        t=25*TF;f=zone_chart(a,e,z,s,v,0,t,focus=z.iloc[0].level_id,bands=True);self.assertEqual(len(f.data[0].x),25);self.assertEqual(f.layout.shapes[0].x1,pd.to_datetime(t,unit='ms',utc=True));self.assertEqual(len(snapshot_table(s,m,t)),1)
        sp,vp=replay(a[:25],e[:25],z);pd.testing.assert_frame_equal(s[s.close_ms.le(t)].reset_index(drop=True),sp.reset_index(drop=True))
    def test_placebo_barriers(self):
        a=arr([103,103,101,102,103,103,100,98,98,97]);e=np.arange(1,len(a)+1)*TF;atr=np.ones(len(a));self.assertEqual(_probe(a,e,atr,1,99,101,1,20*TF)[0],'DEFENSE');self.assertEqual(_probe(a,e,atr,5,99,101,1,20*TF)[0],'BREAK_ACCEPTED');self.assertEqual(_probe(a,e,atr,0,99,101,1,20*TF)[0],'NO_TOUCH');self.assertEqual(_probe(a,e,atr,1,99,101,1,3*TF)[0],'CENSORED')
    def test_controls_and_no_future(self):
        a=arr(np.tile([105,105,105,104,103,103,101,103,105,105],15));e=np.arange(1,len(a)+1)*TF
        l=pd.DataFrame([level(1,99,101)]);z,m=registry(l,int(e[-1]),4);s,v=replay(a,e,z);p=controls(a,e,z,v,0,75*TF,150*TF);self.assertEqual(len(p),len(v));q=p[p.control_pre_ms.notna()];self.assertTrue((q.control_pre_ms<=q.touch_ms-6*TF).all());self.assertFalse(q.duplicated(['control_pre_ms','approach']).any());pd.testing.assert_frame_equal(p,controls(a,e,z,v,0,75*TF,150*TF));self.assertFalse(control_stats(p).empty)
    def test_old_snapshot_fix(self):
        a=arr([103,103,103,101,102,103]);e=np.arange(1,len(a)+1)*TF;lv=pd.DataFrame([level(1,99,101)]);r,v=replay_level(a,e,lv.iloc[0].to_dict(),np.ones(len(a)));s=pd.DataFrame(r);sel=s[s.close_ms.eq(5*TF)].merge(lv[KEY+['last_ms']],on=KEY);f=chart(a[:5],e[:5],lv,s[s.close_ms.le(5*TF)],0,6*TF,['ACTIVO'],asof=5*TF,selected=sel);self.assertGreater(len(f.data),1);xs=[t for tr in f.data[1:] for t in tr.x if t is not None];self.assertLess(min(xs),pd.to_datetime(5*TF,unit='ms',utc=True));self.assertLessEqual(max(xs),pd.to_datetime(5*TF,unit='ms',utc=True))
    def test_empty(self):
        l=pd.DataFrame(columns=list(level(1,99,101)));z,m=registry(l,20*TF);self.assertTrue(z.empty);self.assertTrue(evidence(m,TF).empty)
