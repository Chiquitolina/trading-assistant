"""Read-only audit of completed UQ parents; writes compact aggregate tables only."""
import argparse,hashlib,json,os,shutil, tempfile
from pathlib import Path
import pandas as pd
from engine.live.data.quant_features_geometry_v12 import VERSION,PROFILES,BINS,enrich,select_cohort,matrix_for_cohort


def sha(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()


def parent(run):
    run=Path(run).resolve();p=run/'summary.json';s=json.loads(p.read_text())
    if s.get('phase')!='COMPLETE' or (run/'RUNNING').exists():raise ValueError('Incomplete parent '+str(run))
    if s.get('version') not in ('UQ_FEATURES_V1','UQ_FEATURES_HTF_V1'):raise ValueError('Unsupported parent')
    symbols=s['symbols'];expected={f'events/{x}.csv.gz' for x in symbols}
    if len(expected)!=len(symbols) or expected!={str(x.relative_to(run)) for x in (run/'events').glob('*.csv.gz')}:raise ValueError('Event coverage mismatch')
    if not expected<=set(s['file_hashes']):raise ValueError('Missing parent hashes')
    return run,s,sha(p)


def read_event(run,s,symbol):
    rel=f'events/{symbol}.csv.gz';p=run/rel
    if sha(p)!=s['file_hashes'][rel]:raise ValueError('Hash mismatch '+str(p))
    e=pd.read_csv(p)
    if len(e) and (not e.symbol.eq(symbol).all() or not e.tf.isin(s['tfs']).all() or not e.direction.isin(['LONG','SHORT']).all() or e.duplicated(['pair_id','stage']).any()):raise ValueError('Bad event identity '+str(p))
    return e


def run_audit(runs,out,plan_only=False):
    parents=[parent(x) for x in runs];out=Path(out).resolve()
    if len({r.name for r,_,_ in parents})!=len(parents):raise ValueError('Parent names must be distinct')
    for r,s,_ in parents:
        d=Path(s['dataset']).resolve()
        if out==r or r in out.parents or out in r.parents or out==d or d in out.parents:raise ValueError('Output overlaps source')
    plan=dict(version=VERSION,parents=[dict(path=str(r),name=r.name,summary_sha256=h,dataset_sha256=s['dataset_sha256'],symbols=len(s['symbols']),tfs=s['tfs']) for r,s,h in parents],profiles=PROFILES,bins={k:v[1] for k,v in BINS.items()},selection='First eligible FORMATION per H1, then first H1 per H2; fixed before stage and geometry; retrospective descriptive, no fills',bounds='[lower, upper); 100+ includes 100; POST must finish within split')
    if plan_only:print(json.dumps(plan,indent=2));return plan
    if out.exists():raise FileExistsError(out)
    out.parent.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(out.parent).free<5*1024**3:raise RuntimeError('Need 5 GiB free')
    rows=[];coverage=[]
    for r,s,h in parents:
        parts={k:[] for k in PROFILES};total=0
        for i,symbol in enumerate(s['symbols'],1):
            e=enrich(read_event(r,s,symbol));formations=e[e.stage.eq('FORMATION')];total+=len(formations)
            coverage.append(dict(run=r.name,symbol=symbol,stage_rows=len(e),formations=len(formations),geometry_valid=int(formations.geometry_valid.sum()),atr_consistent=int(formations.geometry_atr_consistent.sum())))
            if len(e):
                cols=['symbol','tf','direction','stage','close_ms','entry_ms','geometry_valid','pullback_ratio','height_atr',*BINS.keys(),*[f'{k}_{h}' for h in s['horizons'] for k in ('return','mfe','mae')]]
                for profile in PROFILES:
                    f=select_cohort(e,profile)
                    if len(f):parts[profile].append(f[list(dict.fromkeys(cols))])
            if i%25==0 or i==len(s['symbols']):print(f'UQ_GEOMETRY {r.name} {i}/{len(s["symbols"])} formations={total}',flush=True)
        if total!=s['formation_pairs'] or sha(r/'summary.json')!=h:raise ValueError('Parent changed or formation count mismatch')
        for profile in PROFILES:
            p=parts.pop(profile)
            if p:rows.extend(matrix_for_cohort(pd.concat(p,ignore_index=True),s,profile,r.name))
            print('UQ_GEOMETRY_MATRIX',r.name,profile,len(rows),flush=True)
    with tempfile.TemporaryDirectory(prefix='.uq_geometry_',dir=out.parent) as tmp:
        t=Path(tmp);pd.DataFrame(rows).to_csv(t/'geometry_matrix.csv',index=False);pd.DataFrame(coverage).to_csv(t/'coverage.csv',index=False)
        manifest=dict(plan,phase='COMPLETE',matrix_rows=len(rows),formation_pairs=sum(x['formations'] for x in coverage),valid_geometry=sum(x['geometry_valid'] for x in coverage),file_hashes={x.name:sha(x) for x in t.iterdir()})
        (t/'summary.json').write_text(json.dumps(manifest,indent=2,allow_nan=False));os.rename(t,out)
    print('UQ_GEOMETRY_COMPLETE',json.dumps({k:manifest[k] for k in ('phase','matrix_rows','formation_pairs','valid_geometry')}));return manifest


def main():
    p=argparse.ArgumentParser();p.add_argument('--run',nargs='+',required=True);p.add_argument('--output',required=True);p.add_argument('--plan',action='store_true');a=p.parse_args();run_audit(a.run,a.output,a.plan)
if __name__=='__main__':main()
