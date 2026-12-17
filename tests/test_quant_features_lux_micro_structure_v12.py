import numpy as np
import pandas as pd
import unittest

from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_atlas as a
from engine.live.data import quant_features_lux_micro_structure_v12 as s

def sample(n=900):
    rng=np.random.default_rng(42);i=np.arange(n)
    p=100+.3*np.sin(i/5)+.15*np.sin(i/18)+rng.normal(0,.018,n)
    return pd.DataFrame(dict(close_ms=(i+1)*s.STEP,open=p,high=p+.03,low=p-.03,close=p,volume=np.ones(n),quote_volume=np.ones(n)*100))

def full():
    b=sample();_,c,_=v.scan(b,5,v.WARM*v.MIN,int(b.close_ms.max()))
    m=a.pre_maps(b,v.WARM*v.MIN)
    return b,c,m,s.history(b,c,m)

class TestStructure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=full()
    def test_replay_exact(self):
        full=self.data
        b,c,m,(iv,an,q)=full
        assert len(q)==len(c)>0
        assert q.quality_ms.eq(q.contact_ms-s.STEP).all()
        assert (q.last_anchor_known_ms<=q.quality_ms).all()
        assert (q.active_min<=q.age_min).all()
        assert (q.continuous_min<=q.active_min).all()
        assert (q.prior_rejections<=q.prior_visits).all()
        assert q.loc[q.family.eq("RANGE"),"anchor_count"].eq(1).all()
        assert (q.loc[q.family.eq("PIVOT_CLUSTER"),"anchor_count"]>=2).all()
        assert (an.known_ms>=an.anchor_ms).all()
        assert (iv.start_ms<=iv.end_ms).all()
        for _,g in iv.groupby("level_id"):
            assert (g.start_ms.iloc[1:].to_numpy()>=g.end_ms.iloc[:-1].to_numpy()).all()
    
    def test_prefix_invariance(self):
        full=self.data
        b,c,m,(iv,an,q)=full
        end=int(b.close_ms.iloc[599])
        p=b[b.close_ms<=end]
        iv2,an2,q2=s.history(p,c[c.contact_ms<=end],m[m.cut_ms<=end])
        pd.testing.assert_frame_equal(q[q.contact_ms<=end].reset_index(drop=True),q2.reset_index(drop=True))
        pd.testing.assert_frame_equal(an[an.known_ms<=end].reset_index(drop=True),an2.reset_index(drop=True))
        keys=["level_id","start_ms","end_ms"]
        clipped=iv[iv.start_ms<=end][keys].copy()
        clipped.end_ms=clipped.end_ms.clip(upper=end)
        pd.testing.assert_frame_equal(clipped.reset_index(drop=True),iv2[keys].reset_index(drop=True))
    
    def test_blocks_mutated_map(self):
        full=self.data
        b,c,m,_=full
        broken=m.copy();broken.loc[broken.index[0],"center"]*=1.01
        with self.assertRaisesRegex(ValueError,"Frozen geometry"):s.history(b,c,broken)
    
    def test_blocks_missing_clock(self):
        full=self.data
        b,c,m,_=full
        with self.assertRaisesRegex(ValueError,"Gapped"):s.history(b.drop(index=7),c,m)
    
    def test_outcome_purge_and_family_baseline(self):
        # Two minute outcomes, same time but different structural strata.
        b=pd.DataFrame(dict(close_ms=np.arange(1,1000)*s.MIN,open=100.,high=100.1,low=99.9,close=100.,volume=1.,quote_volume=100.))
        n=40;z=pd.DataFrame(dict(level_id=[str(i) for i in range(n)],stage="BREAK",direction=1,
            decision_ms=np.arange(1,n+1)*s.MIN,entry_ms=np.arange(2,n+2)*s.MIN,
            period="1970-01",post_evaluable=np.arange(n)<n-1,
            family=["RANGE"]*20+["PIVOT_CLUSTER"]*20))
        for k in s.BINS:z[k]=1. if k!="room_pct" else .25
        out=s.outcomes(b,z)
        assert len(out)==n-1 and np.allclose(out.base_15_bps,-9.999,atol=.01)
        mx=s.matrix(out)
        p=mx[(mx.period=="ALL_PURGED")&(mx.family_scope=="RANGE")&(mx.dimension=="all")&(mx.horizon==15)&(mx.cost=="base")]
        assert len(p)==1 and p.iloc[0].n==20 and p.iloc[0].baseline_n==20
    
    def test_chart_does_not_bridge_inactive_intervals(self):
        import sys
        # Plotly is a normal dashboard dependency; may be in system site-packages in offline test env.
        if "/usr/lib/python3/dist-packages" not in sys.path:sys.path.append("/usr/lib/python3/dist-packages")
        import plotly.graph_objects as go
        from dashboard.views.quant_features_lux_micro_structure_v12_view import lifecycle
        start=10*s.STEP;cut=start+6*s.STEP;hi=cut+s.STEP
        g=sample(50);f=dict(level_id="test",side=1,center=100.,low=99.95,high=100.05)
        maps=pd.DataFrame([dict(**f,cut_ms=cut)])
        intervals=pd.DataFrame([dict(**f,start_ms=start,end_ms=start+2*s.STEP),
            dict(**f,start_ms=start+4*s.STEP,end_ms=hi)])
        anchors=pd.DataFrame([dict(level_id="test",anchor_ms=start,known_ms=start+s.STEP,price=100.),
            dict(level_id="test",anchor_ms=cut,known_ms=hi,price=100.)])
        fig=lifecycle(go.Figure(),g,start,cut,hi,f,maps,intervals,anchors)
        lines=[x for x in fig.data if x.mode=="lines"]
        assert len(lines)==2
        assert lines[0].x[-1]<lines[1].x[0]
        assert lines[1].x[-1]==pd.to_datetime(cut,unit="ms",utc=True)
        assert len([x for x in fig.data if x.mode=="markers"][0].x)==1
        assert fig.to_json()
