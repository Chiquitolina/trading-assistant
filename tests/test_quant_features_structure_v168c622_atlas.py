import unittest
import numpy as np
import pandas as pd
from dashboard.views.quant_features_atlas_v168c622 import atlas_window, overlap_groups, select_levels, atlas_chart, M


def fixture():
    a=pd.DataFrame([dict(symbol='BTCUSDT',method=m,level_tf=tf,level_id=i,origin='HIGH',known_ms=k*M,last_ms=l*M,low=lo,high=hi,center=(lo+hi)/2,pivot1_ms=0,pivot2_ms=30*M) for i,m,tf,k,l,lo,hi in [
      ('a','INDEPENDENT',30,0,120,99,101),('b','HLL_NATIVE',30,90,300,100,102),('c','INDEPENDENT',30,150,360,101.5,103),('d','INDEPENDENT',30,360,450,99,101),('e','INDEPENDENT',5,90,300,99,101),('f','INDEPENDENT',30,0,60,99,101),('g','INDEPENDENT',30,450,600,99,101),('h','INDEPENDENT',30,300,300,99,101)]])
    c=pd.DataFrame([dict(symbol='BTCUSDT',method=m,level_tf=30,level_id=i,close_ms=t*M,approach=side) for i,m,t,side in [('a','INDEPENDENT',60,'SUPPORT'),('a','INDEPENDENT',61,'SUPPORT'),('a','INDEPENDENT',120,'RESISTANCE'),('b','HLL_NATIVE',100,'RESISTANCE'),('b','HLL_NATIVE',300,'RESISTANCE'),('c','INDEPENDENT',200,'SUPPORT')]])
    return a,c

class AtlasAudit(unittest.TestCase):
    def setUp(self):
        self.a,self.c=fixture();self.start=60*M;self.end=450*M;self.methods=['INDEPENDENT','HLL_NATIVE'];self.x,self.q=atlas_window(self.a,self.c,'BTCUSDT',self.start,self.end,self.methods)
    def test_full_window_clips_and_preserves_no_contacts(self):
        d=self.x.set_index('level_id');self.assertEqual(set(d.index),{'a','b','c','d'});self.assertEqual(d.loc['a','draw_start_ms'],self.start);self.assertEqual(d.loc['a','draw_end_ms'],120*M);self.assertEqual(d.loc['d','draw_end_ms'],self.end);self.assertEqual(d.loc['d','contacts'],0);self.assertEqual(d.loc['a','contacts'],2);self.assertEqual(d.loc['a','observed_role'],'MIXTO')
    def test_overlap_requires_price_and_time(self):
        d=overlap_groups(self.x).set_index('level_id');self.assertEqual(d.loc['a','overlap_group'],d.loc['c','overlap_group']);self.assertNotEqual(d.loc['a','overlap_group'],d.loc['d','overlap_group']);self.assertEqual(d.loc['a','direct_overlaps'],1);self.assertEqual(d.loc['b','other_method_overlaps'],2);self.assertEqual(d.loc['c','group_size'],3)
    def test_method_and_raw_rank(self):
        x,_=atlas_window(self.a,self.c,'BTCUSDT',self.start,self.end,['INDEPENDENT']);self.assertEqual(set(x.method),{'INDEPENDENT'});d=overlap_groups(self.x);self.assertEqual(len(select_levels(d,'Más contactos','Todos (bruto)',1)),4);self.assertEqual(len(select_levels(d,'Más contactos','Top por relevancia descriptiva',1)),1);self.assertEqual(len(select_levels(d,'Más contactos','Un representante por grupo',1)),2)
    def test_chart_15_days_and_expiry(self):
        grid=np.tile([100.,102.,98.,101.,1.,100.],(15*1440,1));grid[100,:]=np.nan
        a=self.a.copy();c=self.c.copy();x,q=atlas_window(a,c,'BTCUSDT',0,len(grid)*M,self.methods);x=overlap_groups(x)
        focus=x[x.level_id.eq('a')].iloc[0];fig,valid,total=atlas_chart(grid,0,0,len(grid)*M,x,q,bands=True,focus=focus,anchors=True)
        self.assertEqual(total,720);self.assertEqual(valid,719);self.assertEqual(len(fig.data[0].x),720);self.assertEqual(len(fig.layout.shapes),len(x)+1)
        for sh,r in zip(fig.layout.shapes[:-1],x.sort_values('method',kind='stable').itertuples()):
            self.assertEqual(pd.Timestamp(sh.x0).value//1000000,r.draw_start_ms);self.assertEqual(pd.Timestamp(sh.x1).value//1000000,r.draw_end_ms)
    def test_empty_atlas_price_visible(self):
        x,q=atlas_window(self.a,self.c,'MISSING',self.start,self.end,self.methods);x=overlap_groups(x);self.assertTrue(x.empty);grid=np.tile([100.,102.,98.,101.,1.,100.],(450,1));fig,valid,total=atlas_chart(grid,0,self.start,self.end,x,q);self.assertEqual(total,13);self.assertEqual(len(fig.data),1)
    def test_reject_duplicates_and_bad_contact(self):
        with self.assertRaises(ValueError):atlas_window(pd.concat([self.a,self.a]),self.c,'BTCUSDT',self.start,self.end,self.methods)
        c=self.c.copy();c.loc[1,'close_ms']=130*M
        with self.assertRaises(ValueError):atlas_window(self.a,c,'BTCUSDT',self.start,self.end,self.methods)
