"""Offline V1 aggregation recovery. Source run never modified. Per-symbol SQLite checkpoints."""
import argparse, hashlib, json, os, shutil, sqlite3
from pathlib import Path
from importlib import import_module
import numpy as np
import pandas as pd
from engine.live.data import quant_features_audit_v1 as v
from engine.live.data.quant_features_v1 import Config, Features, METHODS, VARIANTS, HORIZONS, select_pairs

BASELINE = {
'quant_features_v1':'83c3c3cb2aa5cc19afa29fcf93408950fefa18d12ea3c4c1b728daf44792ec4d',
'quant_features_audit_v1':'bdd1af8144cde42df21a7d2eaabab23c16b4c9f65340254ad586a7dcda1dd635',
'rsi_market_history_v351':'39a06c6b40082a11644ca05134eb7ef57eb633dea2dd21d4435603f404861563',
'rsi_pump_divergence_v2':'35ad9877c032c99f8999569845d6b7683add19341109f4ab0f1632828b4f880b',
'rsi_dump_divergence_v23':'932ee2a20c51b723bb5d5ad2fb4b56e856bd5966fa243576dd23837d1ffc5828',
'rsi_market_core':'8d807edf4daebcb877456991ff70c05ce8c669682702f3894b145690de5bbe9e'}
GROUPS=('events','impulses','references')
KEYS=['kind','direction','tf','stage','method','threshold','variant','horizon_min']

def scalar(x):
    if isinstance(x,np.generic): return x.item()
    raise TypeError(type(x).__name__)
def canon(x): return json.dumps(x,sort_keys=True,ensure_ascii=False,allow_nan=False,default=scalar)
def sha(p): return v.file_sha(p)
def atomic_json(p,x):
    t=p.with_suffix(p.suffix+'.tmp'); t.write_text(json.dumps(x,indent=2,ensure_ascii=False,allow_nan=False)); os.replace(t,p)
def csv_atomic(f,p):
    t=p.with_suffix(p.suffix+'.tmp'); f.to_csv(t,index=False); os.replace(t,p)
def read_symbol(src,s):
    frames=[]
    for group in GROUPS:
        f=pd.read_csv(src/group/(s+'.csv.gz'),float_precision='round_trip')
        if not {'symbol','direction','tf','stage','close_ms'}<=set(f): raise ValueError('missing columns '+s+'/'+group)
        if len(f) and (not f.symbol.eq(s).all() or not f.direction.isin(['SHORT','LONG']).all()): raise ValueError('invalid identity '+s+'/'+group)
        frames.append(f)
    return frames

def aggregate_frames(frames,s,plan):
    e,im,ref=frames; m=v.Matrix(plan['calibration_end_ms'],plan['development_end_ms'],plan['end_ms']); rs={}
    for tf in sorted(plan['tfs']):
        for side in ('SHORT','LONG'):
            a,b,c=[f[(f.tf==tf)&(f.direction==side)] for f in frames]
            for method,(_,thresholds) in METHODS.items():
                for threshold in thresholds:
                    if len(b): m.add(b[(b.method==method)&(b.threshold==threshold)],s,'IMPULSE',method,threshold,'BASE')
                    for variant in VARIANTS: m.add(select_pairs(a,method,threshold,variant),s,'DIVERGENCE',method,threshold,variant)
            if len(c):
                for name,g in c.groupby('profile'):
                    m.add(g,s,'LEGACY',name,0,'ORIGINAL')
                    for h in HORIZONS:
                        st=rs.setdefault((name,h),v.Stats()); st.add(g,h,s,plan['end_ms'])
    return m.stats,rs

def calibration_gaps(f,side,cal,end):
    # Identical pre-impulse candidate gate from frozen Features.pairs, without emitting events.
    b=f.b; ok=f.r_ok; cfg=f.cfg; sr=f.rsi if side=='SHORT' else 100-f.rsi; hi=b[:,1] if side=='SHORT' else -b[:,2]
    piv=np.zeros(f.n,bool); piv[1:-1]=ok[:-2]&ok[1:-1]&ok[2:]&(sr[1:-1]>=sr[:-2])&(sr[1:-1]>sr[2:])&(sr[1:-1]>=cfg.rsi_extreme)
    for gap in range(cfg.min_gap,cfg.max_gap+1):
        if f.n<=gap+1: continue
        j=np.flatnonzero(piv); j=j[(j+gap<f.n)&(j>=1)]; i=j+gap
        keep=(f.ends[i]>cal)&(f.ends[i]<=end)&ok[i]&(hi[i]>hi[j])&(sr[j]-sr[i]>=cfg.delta)&(sr[i]>=sr[i-1]); j=j[keep];i=i[keep]
        if not len(i): continue
        windows=v.sliding_window_view(ok,gap+2)[j-1].all(axis=1); mid=np.arange(1,gap)[None,:]+j[:,None]
        keep=windows&(sr[j]-sr[mid].min(axis=1)>=cfg.dip)&(hi[i]>hi[mid].max(axis=1))
        if keep.any(): yield gap

def metadata(dataset,p,s,plan,frames):
    grid,meta=v.load_symbol(dataset,p,s)
    if meta['status']!='COMPLETE': raise ValueError('partial source '+s)
    coverage=[]; calibration=[]
    for tf in sorted(plan['tfs']):
        b,t=v.aggregate(grid,p['origin_ms'],tf); f=Features(b,t,tf,p['start_ms'],plan['calibration_end_ms'],Config(**plan['config']))
        for side in ('SHORT','LONG'):
            a,i,r=[x[(x.tf==tf)&(x.direction==side)] for x in frames]
            for gap in calibration_gaps(f,side,plan['calibration_end_ms'],p['end_ms']): f.impulse(side,gap)
            f.impulse(side,0)
            coverage.append(dict(symbol=s,tf=tf,direction=side,bars=len(b),valid_bars=int(f.ok.sum()),calibration_bars=int(f.cal.sum()),formation_pairs=int(a.stage.eq('FORMATION').sum()),impulse_crossings=len(i),reference_events=len(r)))
        calibration.extend(dict(symbol=s,**x) for x in f.calibration_rows.values())
    return meta['sha256'],coverage,calibration

def init_db(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), identity TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS done (symbol TEXT PRIMARY KEY, source_sha TEXT NOT NULL, coverage TEXT NOT NULL, calibration TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS parts (symbol TEXT NOT NULL, ord INTEGER NOT NULL, kind TEXT NOT NULL, k TEXT NOT NULL, n INTEGER NOT NULL, days TEXT NOT NULL, syms TEXT NOT NULL, a BLOB,b BLOB,c BLOB,d BLOB,e BLOB,f BLOB, PRIMARY KEY(symbol,kind,k));
    CREATE INDEX IF NOT EXISTS parts_key ON parts(kind,k,symbol);''')

def store(db,s,groups,meta):
    with db:
        for kind,stats in zip(('matrix','legacy'),groups):
            for i,(k,st) in enumerate(stats.items()):
                db.execute('INSERT INTO parts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',(s,i,kind,canon(k),st.n,canon(sorted(st.days)),canon(sorted(st.symbols)),*(np.asarray(x,dtype='<f8').tobytes() for x in st.values)))
        db.execute('INSERT INTO done VALUES (?,?,?,?)',(s,meta[0],json.dumps(meta[1],allow_nan=False,default=scalar),json.dumps(meta[2],allow_nan=False,default=scalar)))

def results(db,kind):
    # first occurrence order from original sorted-symbol traversal; preserves V1 ranking ties
    keys=db.execute('SELECT k FROM parts WHERE kind=? GROUP BY k ORDER BY min(symbol || char(1) || printf(\'%09d\',ord))',(kind,)).fetchall()
    for (k,) in keys:
        st=v.Stats()
        for n,days,syms,*vals in db.execute('SELECT n,days,syms,a,b,c,d,e,f FROM parts WHERE kind=? AND k=? ORDER BY symbol',(kind,k)):
            st.n+=n;st.days.update(json.loads(days));st.symbols.update(json.loads(syms))
            for dst,blob in zip(st.values,vals): dst.extend(np.frombuffer(blob,dtype='<f8'))
        yield tuple(json.loads(k)),st.result()

def matrix_frame(db):
    rows={}
    for k,res in results(db,'matrix'):
        row=rows.setdefault(k[:-1],dict(zip(KEYS,k[:-1])));row.update({k[-1]+'_'+n:x for n,x in res.items()})
    f=pd.DataFrame(rows.values())
    if len(f): f['dev_rank_eligible']=(f.dev_evaluable>=50)&(f.dev_symbols>=10);f['check_sample_ok']=(f.check_evaluable>=20)&(f.check_symbols>=5)
    return f

def compare_matrix(old,new):
    if not old.exists():return {'status':'ABSENT'}
    a=pd.read_csv(old,float_precision='round_trip').set_index(KEYS); b=new.set_index(KEYS)
    if not a.index.is_unique or not b.index.is_unique:raise ValueError('duplicate matrix key')
    extra=a.index.difference(b.index); missing=b.index.difference(a.index)
    cols=list(b.columns); common=a.index.intersection(b.index); mismatches={}
    for c in cols:
        if c not in a: mismatches[c]='missing column';continue
        x=a.loc[common,c];y=b.loc[common,c]
        if pd.api.types.is_numeric_dtype(x) and pd.api.types.is_numeric_dtype(y):
            bad=~np.isclose(x.astype(float),y.astype(float),rtol=1e-12,atol=1e-12,equal_nan=True)
        else:bad=~((x==y)|(x.isna()&y.isna()))
        if int(bad.sum()):mismatches[c]=int(bad.sum())
    return dict(status='MATCH' if not len(extra) and not len(missing) and not mismatches else 'DIFFERENT',old_rows=len(a),new_rows=len(b),missing_old=len(missing),extra_old=len(extra),mismatches=mismatches)

def recover(src,out,dataset=None,plan_only=False,min_free_gib=5):
    src=Path(src).resolve();out=Path(out).resolve();plan=json.loads((src/'plan.json').read_text());dataset=Path(dataset or plan['dataset']).resolve()
    if out==src or src in out.parents or out in src.parents or out==dataset or dataset in out.parents or out in dataset.parents: raise ValueError('separate output required')
    actual={n:sha(Path(import_module('engine.live.data.'+n).__file__)) for n in BASELINE}
    if actual!=BASELINE: raise ValueError('V1 source hashes differ: '+canon(actual))
    p,syms=v.validate_plan(dataset,plan['symbols'],plan['tfs']);cal,split=v.split_bounds(p)
    if (plan['version']!=v.VERSION or (cal,split,p['start_ms'],p['end_ms'])!=(plan['calibration_end_ms'],plan['development_end_ms'],plan['start_ms'],plan['end_ms']) or canon(plan['methods'])!=canon(METHODS) or canon(plan['variants'])!=canon(VARIANTS) or canon(plan['horizons'])!=canon(HORIZONS) or canon(plan['reference_profiles'])!=canon(v.REFS)):raise ValueError('frozen plan mismatch')
    for g in GROUPS:
        if {x.name for x in (src/g).glob('*.csv.gz')}!={s+'.csv.gz' for s in syms}: raise ValueError('file coverage mismatch '+g)
    info=dict(source=str(src),output=str(out),dataset=str(dataset),symbols=len(syms),tfs=plan['tfs'],code_hashes=actual,min_free_gib=min_free_gib)
    if plan_only: print(json.dumps(info,indent=2));return info
    out.mkdir(parents=True,exist_ok=True)
    if (out/'summary.json').exists():raise FileExistsError('completed output exists; verify manifest and RUNNING marker')
    if any(out.iterdir()) and not (out/'.recovery.lock').exists():raise ValueError('output must be empty or an existing recovery directory')
    # SQLite exclusive lock through OS flock, released on process death.
    import fcntl
    with (out/'.recovery.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if (out/'summary.json').exists():raise FileExistsError('completed output exists')
        (out/'RUNNING').touch()
        paths=[src/'plan.json',dataset/'plan.json']+[src/g/(s+'.csv.gz') for s in syms for g in GROUPS]+[dataset/(s+ext) for s in syms for ext in ('.npz','.json')]
        if (src/'matrix.csv').exists():paths.append(src/'matrix.csv')
        hashes={str(x):sha(x) for x in paths};identity=canon(dict(hashes=hashes,code=actual,recovery_sha=sha(Path(__file__))))
        db=sqlite3.connect(out/'.recovery.sqlite3');init_db(db)
        try:
            prev=db.execute('SELECT identity FROM settings WHERE id=1').fetchone()
            if prev and prev[0]!=identity:raise ValueError('checkpoint source/code changed')
            if not prev:
                with db:db.execute('INSERT INTO settings VALUES (1,?)',(identity,))
            done={r[0] for r in db.execute('SELECT symbol FROM done')}
            for i,s in enumerate(syms,1):
                if s in done:continue
                if shutil.disk_usage(out).free<min_free_gib*1024**3:raise RuntimeError('disk reserve reached; checkpoint preserved')
                frames=read_symbol(src,s)
                for f in frames:
                    if len(f) and (not f.tf.isin(plan['tfs']).all() or not f.close_ms.between(p['start_ms']+1,p['end_ms']).all()):raise ValueError('out of scope '+s)
                store(db,s,aggregate_frames(frames,s,plan),metadata(dataset,p,s,plan,frames))
                print(f'UQ_RECOVERY {i}/{len(syms)} {s}',flush=True)
            if shutil.disk_usage(out).free<min_free_gib*1024**3:raise RuntimeError('disk reserve reached; checkpoint preserved')
            f=matrix_frame(db); comparison=compare_matrix(src/'matrix.csv',f);atomic_json(out/'matrix_comparison.json',comparison)
            print('MATRIX_COMPARISON',canon(comparison),flush=True)
            if comparison['status']=='DIFFERENT' and (comparison['extra_old'] or comparison['mismatches']):raise ValueError('original matrix disagrees; investigate before finalizing')
            coverage=[];calibration=[];source_hashes={}
            for s,h,c,k in db.execute('SELECT symbol,source_sha,coverage,calibration FROM done ORDER BY symbol'):
                source_hashes[s]=h;coverage.extend(json.loads(c));calibration.extend(json.loads(k))
            if any(sha(Path(x))!=h for x,h in hashes.items()) or (dataset/'.fetch.lock').exists():raise ValueError('source changed during recovery')
            for g in GROUPS:
                (out/g).mkdir(exist_ok=True)
                for s in syms:
                    a=src/g/(s+'.csv.gz');b=out/g/a.name
                    if b.exists():
                        if sha(b)!=hashes[str(a)]:raise ValueError('recovery copy differs '+str(b))
                    else:
                        if shutil.disk_usage(out).free-a.stat().st_size<min_free_gib*1024**3:raise RuntimeError('disk reserve reached; checkpoint preserved')
                        tmp=b.with_suffix('.tmp');shutil.copyfile(a,tmp)
                        if sha(tmp)!=hashes[str(a)]:raise ValueError('source changed during copy '+str(a))
                        os.replace(tmp,b)
            csv_atomic(f,out/'matrix.csv');eligible=f[f.dev_rank_eligible] if len(f) else f
            for metric,name in [('dev_return_mean','top_return'),('dev_balanced_05_pct','top_balanced')]:
                rank=eligible.sort_values([metric,'dev_evaluable'],ascending=False).groupby(['kind','direction','tf','stage','horizon_min'],sort=False).head(10) if len(f) else f
                csv_atomic(rank,out/(name+'.csv'))
            csv_atomic(pd.DataFrame([dict(profile=k[0],horizon_min=k[1],**r) for k,r in sorted(results(db,'legacy'))]),out/'legacy_full.csv')
            csv_atomic(pd.DataFrame(coverage),out/'coverage.csv');csv_atomic(pd.DataFrame(calibration),out/'calibration.csv');atomic_json(out/'plan.json',plan)
            manifest=dict(plan,dataset=str(dataset),phase='COMPLETE',recovery='V1.1',original_run=str(src),original_run_manifest_missing=not (src/'summary.json').exists(),original_generation_provenance='unverified for interrupted run; current source verified against frozen V1',recovery_code_sha256=sha(Path(__file__)),original_input_hashes=hashes,matrix_comparison=comparison,code_hashes=actual,source_hashes=source_hashes,dataset_sha256=hashlib.sha256(json.dumps([p,source_hashes],sort_keys=True).encode()).hexdigest(),matrix_rows=len(f),formation_pairs=sum(x['formation_pairs'] for x in coverage),impulse_crossings=sum(x['impulse_crossings'] for x in coverage),reference_events=sum(x['reference_events'] for x in coverage),file_hashes={str(x.relative_to(out)):sha(x) for x in sorted(out.rglob('*')) if x.is_file() and not x.name.startswith('.') and x.name not in ('RUNNING','summary.json')})
            atomic_json(out/'summary.json',manifest);(out/'RUNNING').unlink();print('UQ_RECOVERY_COMPLETE',canon({k:manifest[k] for k in ('matrix_rows','formation_pairs','impulse_crossings','reference_events','dataset_sha256')}),flush=True);return manifest
        finally:db.close()

def main():
    a=argparse.ArgumentParser();a.add_argument('--source',required=True);a.add_argument('--output',required=True);a.add_argument('--dataset');a.add_argument('--plan',action='store_true');a.add_argument('--min-free-gib',type=float,default=5);x=a.parse_args();recover(x.source,x.output,x.dataset,x.plan,x.min_free_gib)
if __name__=='__main__':main()
