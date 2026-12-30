import json,unittest
from pathlib import Path
import numpy as np
import pandas as pd
import duckdb
from v14.validate import P,ms,FWD,END
from v13.engine import context
OUT=P/'results'
@unittest.skipUnless((OUT/'summary.json').exists(),'Research outputs not installed')
class RealOutputTests(unittest.TestCase):
    def test_audit_and_families(self):
        m=json.loads((OUT/'summary.json').read_text());a=pd.read_csv(OUT/'coverage.csv')
        self.assertEqual(len(a),len(m['requested_symbols'])*31)
        self.assertTrue(a.status.isin(['absent','verified']).all())
        d=pd.read_csv(OUT/'matched.csv')
        self.assertTrue((d.groupby('split').size()==64).all())
        self.assertTrue((d.coverage.dropna()<=1).all())
    def test_historical_archive_parity(self):
        oldpath=P.parent/"v13/full_results/coverage.csv"
        if not oldpath.exists():self.skipTest("V1.3 coverage unavailable")
        new=pd.read_csv(OUT/"coverage.csv");new=new[new.period.str.len()==7]
        old=pd.read_csv(oldpath)
        pair=new.merge(old,left_on=["symbol","period"],right_on=["symbol","month"],suffixes=("_new","_old"),validate="one_to_one")
        self.assertEqual(len(pair),len(new));self.assertTrue((pair.status_new==pair.status_old).all())
        verified=pair[pair.status_new.eq("verified")];self.assertTrue((verified.sha256_new==verified.sha256_old).all())
    def test_forward_labels_and_context(self):
        with duckdb.connect() as c:
            path=str(OUT/'observations/*/*/*.parquet')
            n,bad=c.execute("SELECT count(*),count(*) FILTER(WHERE available_at<? OR label_available_at>? OR label_available_at-available_at!=horizon*60000) FROM read_parquet(?,hive_partitioning=true)",[ms(FWD),ms(END),path]).fetchone()
            self.assertGreater(n,0);self.assertEqual(bad,0)
            duplicate=c.execute("SELECT count(*)-count(DISTINCT (symbol,available_at,horizon)) FROM read_parquet(?,hive_partitioning=true)",[path]).fetchone()[0]
            self.assertEqual(duplicate,0)
        sn=pd.read_parquet(OUT/'snapshots.parquet')
        self.assertNotIn('range_pct',sn.columns)
        subset=sn[sn.available_at.isin(sorted(sn.available_at.unique())[10:20])]
        calc=context(subset[['symbol','available_at','quote60','ret60']]).sort_values(['symbol','available_at'])
        actual=subset.sort_values(['symbol','available_at'])
        np.testing.assert_allclose(calc.rank_pct,actual.rank_pct)
        np.testing.assert_allclose(calc.breadth,actual.breadth)
        np.testing.assert_allclose(calc['rank'],actual['rank'])
    def test_frozen_training_counts(self):
        d=pd.read_csv(OUT/'incremental.csv')
        self.assertEqual(len(d),24)
        self.assertTrue((d.groupby('horizon').n_train.nunique()==1).all())
        self.assertTrue((d.groupby(['split','horizon']).n_eval.nunique()==1).all())
if __name__=='__main__':unittest.main()
