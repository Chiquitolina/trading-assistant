"""Read-only versioned Parquet store. DuckDB predicate pushdown; Arrow fallback."""
from pathlib import Path
import json
import pandas as pd
import pyarrow.parquet as pq
try:
    import duckdb
except ImportError:
    duckdb = None

DATA = Path(__file__).resolve().parents[1]/'data'
class Store:
    def __init__(self, root=DATA, engine='auto'):
        self.root=Path(root)
        self.manifest=json.loads((self.root/'manifest.json').read_text())
        self.engine='duckdb' if engine=='auto' and duckdb else ('arrow' if engine=='auto' else engine)
        if self.engine not in ('duckdb','arrow') or (self.engine=='duckdb' and not duckdb):
            raise RuntimeError('Motor no disponible: '+self.engine)
    def read(self, name, filters=()):
        if name not in self.manifest:
            raise ValueError('Tabla desconocida')
        path=self.root/(name+'.parquet')
        columns=set(pq.read_schema(path).names)
        for col,op,val in filters:
            if col not in columns or op not in ('=','>=','<=','>','<','in'):
                raise ValueError('Filtro no permitido')
            if op=='in' and not val:
                return pq.read_table(path).slice(0,0).to_pandas()
        if self.engine=='arrow':
            return pd.read_parquet(path,filters=[(c,'==' if op=='=' else op,v) for c,op,v in filters] or None)
        clauses=[]; params=[str(path)]
        for col,op,val in filters:
            if op=='in':
                clauses.append(f'"{col}" IN ('+','.join('?' for _ in val)+')')
                params.extend(val)
            else:
                clauses.append(f'"{col}" {op} ?');params.append(val)
        sql='SELECT * FROM read_parquet(?)'+(' WHERE '+' AND '.join(clauses) if clauses else '')
        with duckdb.connect(':memory:',config={'threads':2}) as conn:
            return conn.execute(sql,params).df()
    def symbols(self, universe='COIN'):
        t=self.read('instrument_catalog')
        return sorted(t.symbol if universe=='Todos' else t.loc[t.underlying_type==universe,'symbol'])
    def candles(self,symbol,day,cutoff=None):
        f=[('symbol','=',symbol),('day','=',day)]
        if cutoff is not None:f.append(('available_at','<=',int(cutoff)))
        return self.read('candles',f).sort_values('open_ms').reset_index(drop=True)
    def flow(self,day,cutoff=None):
        start=int(pd.Timestamp(day,tz='UTC').timestamp()*1000)
        f=[('time','>',start),('time','<=',start+86_400_000 if cutoff is None else min(int(cutoff),start+86_400_000))]
        return self.read('flow15',f)
