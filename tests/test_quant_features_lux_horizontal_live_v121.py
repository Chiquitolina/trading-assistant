import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile
import pandas as pd
from dashboard.views import quant_features_lux_horizontal_live_v121_helpers as h
from dashboard.views import quant_features_lux_horizontal_live_v12_view as view

T=300*h.STEP

def frame(n=6,missing=(),segment_change=None):
    return pd.DataFrame([dict(minute_ms=T+i*h.MIN,complete=True,segment=1 if segment_change is None or i<segment_change else 2,
                              open=100,high=100.08,low=99.98,close=100.01,buy=80.,sell=20.,delta=60.,cvd=60.*(i+1),
                              last_ms=T+(i+1)*h.MIN-5000) for i in range(n) if i not in missing])

def zone(low=100.02,high=100.07):
    return dict(zone_id='a',low=low,high=high,center=(low+high)/2,first_seen_ms=T-h.STEP)

def row(t=T+6*h.MIN):
    return dict(symbol='BTCUSDT',source='V2',zone_id='a',side='ARRIBA',price=100.01,quote_ms=t,structure_ms=T,
                distance_pct=.01,state='CONTACTO_NUEVO',compression_2h=.8)

class Tests(unittest.TestCase):
    def test_coverage_and_rank(self):
        now=T+6*h.MIN
        m=dict(version='UQ_LUX_HORIZONTAL_LIVE_V11',created_ms=now,cutoff_ms=T,source_ok=True,
               rows=[row(now),dict(row(now),symbol='STALEUSDT',quote_ms=now-61_000),dict(row(now),source='V1')])
        self.assertEqual([x['symbol'] for x in h.valid_rows(m,now)],['BTCUSDT'])
        self.assertEqual(h.valid_rows(m,now+41_000),[])
        self.assertEqual(h.ranked_rows([row()],.5,comp_only=True),[row()])
        self.assertEqual(h.ranked_rows([row()],.5,side='ABAJO'),[])
    def test_bar_aggregation(self):
        self.assertEqual(len(h.aggregate_candles(frame(),1)),6)
        self.assertEqual(len(h.aggregate_candles(frame(),5)),1)
        self.assertEqual(len(h.aggregate_candles(frame(missing=(2,)),5)),0)
        self.assertEqual(len(h.aggregate_candles(frame(segment_change=2),5)),0)
        m=frame();m.loc[2,'complete']=False
        self.assertEqual(len(h.aggregate_candles(m,5)),0)
    def test_focus_keeps_remote_band_out(self):
        m=frame()
        lim=h.focus_limits(h.aggregate_candles(m),pd.DataFrame(),m,zone(150,160))
        self.assertLess(lim[1],101)
        self.assertLess(lim[0],m.low.min())
        self.assertGreater(lim[1],m.high.max())
    def test_diagnosis_requires_baseline_contact_and_freshness(self):
        m=frame();now=T+6*h.MIN
        metrics=dict(relative=2.1,latest=dict(minute_ms=T+5*h.MIN,buy=80,sell=20,move_bps=1))
        self.assertEqual(h.diagnosis(m,metrics,zone(),row(now),now,True)['tone'],'watch')
        self.assertEqual(h.diagnosis(m,dict(metrics,relative=None),zone(),row(now),now,True)['tone'],'neutral')
        self.assertEqual(h.diagnosis(m,metrics,zone(120,130),row(now),now,True)['tone'],'neutral')
        self.assertEqual(h.diagnosis(m,metrics,zone(),row(now),now,False)['tone'],'neutral')
        self.assertEqual(h.diagnosis(m,metrics,dict(zone(),first_seen_ms=now),row(now),now,True)['tone'],'neutral')
    def test_chart_serialization_and_y_scale(self):
        m=frame();z=zone();far=dict(zone(150,160),zone_id='far')
        b=pd.DataFrame([dict(bucket_ms=T+5000,side='BUY',quote=50000,n=5,max_agg_quote=10000,low=100,high=100.01,price=100.005)])
        seg=pd.DataFrame([dict(start_ms=T,end_ms=T+6*h.MIN)])
        fig,lim=view.micro_chart(m,b,seg,T,T+6*h.MIN,1,[z,far],z,100.,None,None,'BTCUSDT',True)
        self.assertLess(lim[1],101);self.assertEqual(list(fig.layout.yaxis.range),lim)
        self.assertTrue(fig.to_json())
        for shape in fig.layout.shapes:
            if shape.yref=='y':self.assertLess(float(shape.y1),101)
        par=dict(bars=[[T+i*h.STEP,100,100.08,99.98,100.01,1,100] for i in range(-3,1)])
        self.assertTrue(view.context_chart(par,[z,far],z,100,T,3,T,T+6*h.MIN,'BTCUSDT',True).to_json())
    def test_event_does_not_draw_current_map(self):
        m=frame();b=pd.DataFrame();seg=pd.DataFrame()
        fig,lim=view.micro_chart(m,b,seg,T,T+6*h.MIN,1,[zone()],zone(),100,T+h.MIN,None,'BTCUSDT',True)
        self.assertFalse(any(trace.name=='Zona foco' for trace in fig.data))

    def test_integrated_render_smoke(self):
        class Stub:
            def __init__(self):
                self.session_state={};self.charts=[];self.warnings=[]
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def columns(self,n):return [self]*(n if isinstance(n,int) else len(n))
            def selectbox(self,label,options,**kw):
                return self.session_state.get(kw.get('key'),options[kw.get('index',0)])
            def slider(self,label,lo,hi,value,*args,**kw):return value
            def checkbox(self,label,value=False,**kw):return value
            def text_input(self,*args,**kw):return ''
            def multiselect(self,*args,**kw):return kw['default']
            def number_input(self,*args,**kw):return kw['value']
            def button(self,*args,**kw):return False
            def plotly_chart(self,fig,**kw):self.charts.append(fig.to_json())
            def warning(self,msg):self.warnings.append(msg)
            def __getattr__(self,key):return lambda *args,**kw:self
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);folder=base/'flow';radar=base/'radar';parent=base/'parent'
            for d in (folder,radar,parent/'state'):d.mkdir(parents=True)
            now=T+6*h.MIN+10_000
            p=dict(bars=[[T+i*h.STEP,100,100.08,99.98,100.01,1,100] for i in range(-3,1)],
                   last_ms=T,maps={'V2':[dict(low=100.02,high=100.07,memory_id='a',first_seen_ms=T-h.STEP,
                                            families=['RANGE_HIGH_12H'],anchors=['a'])]})
            zz=view.groups(p['maps']['V2'])[0]
            rr=dict(row(now),zone_id=zz['zone_id'],center=zz['center'],members=1,anchors=1,families='RANGE_HIGH_12H',quality_complete=True)
            view.v.writej(parent/'state'/'BTCUSDT.json',p)
            view.v.writej(parent/'snapshot.json',dict(requested=290,statuses=[dict(symbol='BTCUSDT',last_ms=T)]))
            view.v.writej(radar/'snapshot.json',dict(version='UQ_LUX_HORIZONTAL_LIVE_V11',source_ok=True,
                       created_ms=now,cutoff_ms=T,requested=290,rows=[rr]))
            # With no V1.2 database, structural view is still usable.
            st=Stub()
            with patch.object(view.v,'now_ms',return_value=now):view.render(st,folder,radar,parent)
            self.assertEqual(len(st.charts),1,st.warnings)
            store=view.v.Store(folder/'aggflow.sqlite3')
            for i in range(7):
                store.add(view.v.Trade('BTCUSDT',i,T+i*h.MIN,100.,2.,'BUY'))
            store.flush();store.db.close()
            view.v.writej(folder/'snapshot.json',dict(version=view.v.VERSION,connected=True,created_ms=now,
                       active_count=1,max_symbols=12,statuses=[dict(symbol='BTCUSDT',status='RECIBIENDO',last_trade_ms=T+6*h.MIN)]))
            st=Stub()
            with patch.object(view.v,'now_ms',return_value=now):view.render(st,folder,radar,parent)
            self.assertEqual(len(st.charts),2,st.warnings)
            self.assertEqual(st.warnings,[])

if __name__=='__main__':unittest.main()
