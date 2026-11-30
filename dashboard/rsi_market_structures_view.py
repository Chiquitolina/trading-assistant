"""V3.4 read-only research view. PRE hidden outcome by default."""
from datetime import datetime, timezone, timedelta
import json
import sqlite3
import pandas as pd
import streamlit as st
import redis
from engine.live.data.rsi_market_core import PERIODS, TF_MS
from engine.live.data.rsi_market_structures import FAMILIES, MAX_POST, structure_path, status_key, open_structures, detail
from dashboard.views.rsi_market_structures_chart import chart



def render_structures(host='127.0.0.1',port=6379,db=0):
    st.subheader('RSI Structural Research V3.4')
    st.caption('Detección independiente del precio. Solo velas cerradas; geometría congelada. No es una estrategia validada.')
    with st.expander('Estado de captura',expanded=False):
        try:
            r=redis.Redis(host=host,port=port,db=db,decode_responses=True,socket_timeout=3,socket_connect_timeout=3)
            st.caption('Último lote de cada TF: scanned/eligible son del lote, no totales históricos.')
            st.dataframe([dict(tf=tf,**(json.loads(v) if v else {'phase':'PENDING'})) for tf,v in zip(TF_MS,r.mget([status_key(t) for t in TF_MS]))],hide_index=True)
        except Exception as exc: st.warning(f'Estado Redis no disponible: {exc}')
    p=structure_path()
    if not p.exists(): st.info('La base se crea al procesar el primer cierre con V3.4 habilitado.'); return
    st.caption(f'Archivo: {p.name} · {p.stat().st_size/1024**2:.1f} MiB (sin WAL) · Actualizar página para releer.')
    show_post=st.checkbox('Mostrar POST y resultados',value=False,key='rsi34_show_post')
    cols=st.columns(3); tf=cols[0].selectbox('Timeframe',list(TF_MS),key='rsi34_tf'); period=cols[1].selectbox('RSI',PERIODS,key='rsi34_period'); family=cols[2].selectbox('Familia',['ALL',*FAMILIES],key='rsi34_family')
    kinds={'HORIZONTAL':['RESISTANCE','SUPPORT','RANGE'],'TRENDLINE':['UPPER_ASC','UPPER_DESC','LOWER_ASC','LOWER_DESC'],'COMPRESSION':['CONVERGING'],'RECONSTRUCTION':['RECONSTRUCTION_UP','RECONSTRUCTION_DOWN']}
    geometry=st.selectbox('Tipo de estructura',['ALL',*(kinds[family] if family!='ALL' else [k for group in kinds.values() for k in group])],key='rsi34_geometry')
    today=datetime.now(timezone.utc).date(); days=st.date_input('Confirmación UTC',(today-timedelta(days=2),today),key='rsi34_dates')
    if not isinstance(days,(tuple,list)) or len(days)!=2: return
    start=int(datetime.combine(days[0],datetime.min.time(),tzinfo=timezone.utc).timestamp()*1000); end=int(datetime.combine(days[1]+timedelta(days=1),datetime.min.time(),tzinfo=timezone.utc).timestamp()*1000)
    symbol=st.text_input('Símbolo exacto (vacío = todos)',key='rsi34_symbol').strip().upper()
    kind=st.selectbox('Comportamiento POST',['ALL','CONTACT','DEFENSE','BREAK_UP','BREAK_DOWN','RETEST','RETEST_HELD','RECLAIM','GAP','GEOMETRY_EXPIRED','OUT_OF_DOMAIN','COMPLETED'],key='rsi34_kind') if show_post else 'ALL'
    where=['tf=?','period=?','confirmed_ms>=?','confirmed_ms<?']; args=[tf,period,start,end]
    if family!='ALL': where.append('family=?'); args.append(family)
    if geometry!='ALL': where.append('kind=?'); args.append(geometry)
    if symbol: where.append('symbol=?'); args.append(symbol)
    if kind!='ALL': where.append('EXISTS (SELECT 1 FROM transitions t WHERE t.id=structures.id AND t.kind=?)'); args.append(kind)
    clause=' AND '.join(where)
    try:
        with open_structures() as c:
            c.execute('BEGIN')
            count=c.execute('SELECT COUNT(*) FROM structures WHERE '+clause,args).fetchone()[0]; st.metric('Estructuras en la selección',count)
            if not count: return
            if show_post:
                st.dataframe([dict(r) for r in c.execute('SELECT family,state,COUNT(*) AS n FROM structures WHERE '+clause+' GROUP BY family,state',args)],hide_index=True)
            else:
                st.dataframe([dict(r) for r in c.execute('SELECT family,kind,COUNT(*) AS n FROM structures WHERE '+clause+' GROUP BY family,kind',args)],hide_index=True)
            # PRE-only view omits state/results and filters using only known PRE.
            page=st.number_input('Página (100 filas)',min_value=1,max_value=max(1,(count+99)//100),value=1,key='rsi34_page')
            columns='id,symbol,tf,period,family,kind,confirmed_ms,first_seen_ms'+(',state,last_ms' if show_post else '')
            rows=[dict(r) for r in c.execute(f'SELECT {columns} FROM structures WHERE {clause} ORDER BY confirmed_ms DESC,id LIMIT 100 OFFSET ?',args+[100*(page-1)])]
            if not rows: return
            df=pd.DataFrame(rows); df['confirmed_utc']=pd.to_datetime(df.confirmed_ms,unit='ms',utc=True); st.dataframe(df.drop(columns=['id','confirmed_ms']),hide_index=True)
            labels={r['id']:f"{r['symbol']} · {r['kind']} · {pd.to_datetime(r['confirmed_ms'],unit='ms',utc=True)} · {r['id'][:8]}" for r in rows}
            sid=st.selectbox('Estructura',list(labels),format_func=labels.get,key='rsi34_id')
            e,post,transitions=detail(c,sid)
            st.write({'anclajes':e['anchors'],'bandas':e['bounds'],'contexto precio independiente':{k:v['label'] for k,v in e['price_context'].items()}})
            extend=st.checkbox('Extender geometría congelada',True,key='rsi34_extend')
            horizon=st.select_slider('Horizonte POST (velas)',options=[5,10,15,30,60,120],value=120,key='rsi34_horizon') if show_post else 120
            st.plotly_chart(chart(e,post,transitions,show_post,extend,True,horizon),use_container_width=True)
            if show_post:
                st.caption(f"Estado actual: {e['state']} · {len(post)} velas POST archivadas. La ausencia de un hecho durante seguimiento no equivale a NO definitivo.")
                shown=[t for t in transitions if t['close_ms']<=e['confirmed_ms']+horizon*TF_MS[tf]]; st.dataframe(pd.DataFrame(shown),hide_index=True)
            payload=dict(structure={k:v for k,v in e.items() if show_post or k not in ('state','last_ms')})
            if show_post: payload.update(post=[b for b in post if b['timestamp']+TF_MS[tf]<=e['confirmed_ms']+horizon*TF_MS[tf]],transitions=shown)
            st.download_button('Exportar evidencia JSON',json.dumps(payload,ensure_ascii=False).encode(),sid+'.json','application/json')
            st.download_button('Exportar página CSV',df.to_csv(index=False).encode(),'rsi34_page.csv','text/csv')
    except (sqlite3.Error,OSError,ValueError) as exc: st.warning(f'Consulta estructural no disponible: {exc}')
