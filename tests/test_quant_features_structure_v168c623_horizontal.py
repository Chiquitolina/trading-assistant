import unittest
import numpy as np
import pandas as pd
from engine.live.data.quant_features_horizontal_v168c623 import replay_level, anchor_audit, audit, visit_stats, representatives, snapshot, TF, STATE_COLUMNS, VISIT_COLUMNS
from dashboard.views.quant_features_horizontal_v168c623_view import intervals, chart, manual_matches


def level(**kwargs):
    return dict(dict(symbol='BTCUSDT',method='INDEPENDENT',level_tf=30,level_id='a',origin='HIGH',known_ms=TF,last_ms=20*TF,low=99.,high=101.,center=100.,pivot1_ms=0,pivot2_ms=4*TF),**kwargs)

def arr(close):
    c=np.asarray(close,float);return np.column_stack([c,c+.2,c-.2,c,np.ones(len(c)),np.ones(len(c))])

def scenario():
    # Two separated bars, touch, defense; two separated bars, touch, accepted break,
    # then below-zone rearm and resistance retest followed by defense.
    a=arr([103,103,103,101,102,103,103,100,98,98,97,97,99,98,97,97]);e=np.arange(1,len(a)+1)*TF
    return a,e

class Horizontal(unittest.TestCase):
    def test_defense_flip_revalidation(self):
        a,e=scenario();rows,v=replay_level(a,e,level(),np.ones(len(a)));s=pd.DataFrame(rows).set_index('close_ms');self.assertEqual([x['result'] for x in v],['DEFENSE','BREAK_ACCEPTED','DEFENSE']);self.assertEqual(s.loc[5*TF,'state'],'ACTIVO');self.assertEqual(s.loc[10*TF,'role'],'RESISTANCE');self.assertEqual(s.loc[10*TF,'state'],'PERDIDO');self.assertEqual(s.loc[14*TF,'state'],'ACTIVO');self.assertEqual(s.loc[14*TF,'flips_pre'],1)
    def test_no_birth_touch_and_no_repeated_chatter(self):
        a=arr([101,101,101,101,103,103,101,101,101,101,101,101]);e=np.arange(1,len(a)+1)*TF;r,v=replay_level(a,e,level(),np.ones(len(a)));self.assertEqual(len(v),1);self.assertEqual(v[0]['touch_ms'],7*TF);self.assertEqual(v[0]['result'],'TIMEOUT')
    def test_prefix_invariance(self):
        a,e=scenario();r,v=replay_level(a,e,level(),np.ones(len(a)));r2,v2=replay_level(a[:9],e[:9],level(),np.ones(9));pd.testing.assert_frame_equal(pd.DataFrame(r[:9]),pd.DataFrame(r2));self.assertEqual(v2[-1]['result'],'CENSORED_END')
    def test_gap_censors_and_does_not_bridge(self):
        a,e=scenario();a[4]=np.nan;r,v=replay_level(a,e,level(),np.ones(len(a)));self.assertEqual(v[0]['result'],'CENSORED_GAP');self.assertEqual(r[4]['state'],'UNKNOWN');self.assertIsNone(r[5]['last_defense_ms'])
    def test_expiry_and_birth(self):
        a,e=scenario();lv=level(known_ms=3*TF,last_ms=8*TF);r,v=replay_level(a,e,lv,np.ones(len(a)));s=pd.DataFrame(r);self.assertEqual(s.close_ms.min(),3*TF);self.assertEqual(s.close_ms.max(),8*TF);g=intervals(s,pd.DataFrame([lv]),0,20*TF);self.assertEqual(g.start_ms.min(),3*TF);self.assertEqual(g.end_ms.max(),8*TF)
    def test_manual_and_representatives(self):
        a,e=scenario();r,_=replay_level(a,e,level(),np.ones(len(a)));s=snapshot(pd.DataFrame(r),5*TF);q=s.copy();q['level_id']='b';q['center']=100.1;q['low']=99.1;q['high']=101.1;g=pd.concat([s,q],ignore_index=True);self.assertEqual(len(representatives(g,3)),1);self.assertTrue(manual_matches(g,[100],0).iloc[0].matched);self.assertFalse(manual_matches(g,[105],0).iloc[0].matched)
    def test_split_censor(self):
        a,e=scenario();_,v=replay_level(a,e,level(),np.ones(len(a)));s,q=visit_stats(pd.DataFrame(v),0,4*TF,20*TF);self.assertEqual(q.iloc[0].result,'CENSORED_BOUNDARY');self.assertEqual(s[s.period.eq('DEV')].iloc[0].evaluable,0)
    def test_anchor_audit(self):
        a=arr(np.full(30,98.));a[5,1]=100.;a[13,1]=100.2;e=np.arange(1,len(a)+1)*TF;lv=level(pivot1_ms=5*TF,pivot2_ms=13*TF,known_ms=17*TF,center=100.1);self.assertEqual(anchor_audit(a,e,lv)['anchor_status'],'VERIFIED');self.assertEqual(anchor_audit(a,e,dict(lv,known_ms=16*TF))['anchor_status'],'FAIL');a[7]=np.nan;self.assertEqual(anchor_audit(a,e,lv)['anchor_status'],'UNKNOWN')
    def test_chart_and_snapshot(self):
        a,e=scenario();lv=pd.DataFrame([level()]);r,v=replay_level(a,e,level(),np.ones(len(a)));s=pd.DataFrame(r);q=pd.DataFrame(v);f=chart(a,e,lv,s,0,16*TF,['ACTIVO','OBSERVACION','PERDIDO'],focus=('INDEPENDENT','a'),visits=q,bands=True);self.assertEqual(len(f.data[0].x),16);self.assertGreater(len(f.layout.shapes),0);t=5*TF;sn=snapshot(s,t).merge(lv[['symbol','method','level_tf','level_id','last_ms']],on=['symbol','method','level_tf','level_id']);f=chart(a[:5],e[:5],lv,s[s.close_ms.le(t)],0,6*TF,['ACTIVO'],asof=t,selected=sn);self.assertEqual(len(f.data[0].x),5)
    def test_audit_empty(self):
        a,e=scenario();s,v,p=audit(a,e,pd.DataFrame(columns=list(level())));self.assertEqual(list(s),STATE_COLUMNS);self.assertEqual(list(v),VISIT_COLUMNS);self.assertTrue(p.empty)
