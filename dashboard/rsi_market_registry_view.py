"""Read-only V3.1 event inspector, independent of live Redis availability."""
from datetime import datetime, timezone, timedelta
import sqlite3
import json
import time

import pandas as pd
import redis
import streamlit as st

from engine.live.data.rsi_market_core import PERIODS, TF_MS, PREFIX, boundary
from engine.live.data.rsi_market_registry import open_registry, search, get_event, registry_path, registry_status_key
from dashboard.views.rsi_market_exhaustion_view import KINDS
from engine.live.data.rsi_market_lifecycle import read_post, aggregate, HORIZONS, status_key as post_status_key
from engine.live.data.rsi_market_post_rsi import status_key as post_rsi_status_key


def stamp(ms):
    return datetime.fromtimestamp(ms/1000,timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')


def plot_event(payload,low,high,post=None,post_origin="PENDING"):
    from dashboard.views.rsi_market_quality_view import render_quality
    render_quality(payload['event'],payload['evidence'],low,high,post=post or (),key='rsi_registry_quality',exact=True,post_origin=post_origin)


def render_registry(host='127.0.0.1',port=6379,db=0):
    st.markdown('## Exhaustion Event Registry · V3.3.2')
    st.caption('Candidatos únicos archivados desde la primera observación. Evidencia PRE congelada; POST oculto por defecto. Fechas UTC.')
    if st.button('Actualizar registro',key='rsi_reg_refresh'): pass  # clicking triggers a rerun
    try:
        client=redis.Redis(host=host,port=port,db=db,decode_responses=True,socket_timeout=3,socket_connect_timeout=2)
        raw=client.mget([f'{PREFIX}:status']+[registry_status_key(tf) for tf in TF_MS]+[post_status_key(tf) for tf in TF_MS]+[post_rsi_status_key(tf) for tf in TF_MS]); worker=json.loads(raw[0]) if raw[0] else {}
        if not worker.get('registry_enabled') or worker.get('phase')!='RUNNING': st.warning('Registro en vivo no confirmado como activo. El histórico guardado sigue disponible.')
        now=int(time.time()*1000)
        with st.expander('Estado de persistencia por timeframe'):
            for tf,r,pr,rr in zip(TF_MS,raw[1:1+len(TF_MS)],raw[1+len(TF_MS):1+2*len(TF_MS)],raw[1+2*len(TF_MS):]):
                info=json.loads(r) if r else {}
                if tf not in worker.get('active_tfs',[]): st.caption(f'{tf}: no activo'); continue
                if not info or info.get('phase')!='OK' or info.get('close_ms')!=boundary(now,tf):
                    st.warning(f'{tf}: {info.get("error", "pendiente o atrasado")}')
                else: st.write(f'{tf}: OK · {stamp(info["close_ms"])} · nuevos {info["inserted"]}')
                pi=json.loads(pr) if pr else {}
                if not worker.get('post_enabled') or pi.get('phase')!='OK' or pi.get('close_ms')!=boundary(now,tf): st.warning(f'{tf} POST: {pi.get("error", "pendiente, desactivado o atrasado")}')
                else: st.caption(f'{tf} POST: OK · {stamp(pi["close_ms"])}')
                ri=json.loads(rr) if rr else {}
                if not worker.get('post_rsi_enabled') or ri.get('phase')!='OK' or ri.get('close_ms')!=boundary(now,tf): st.warning(f'{tf} RSI POST: {ri.get("error", "pendiente, desactivado o atrasado")}')
                else: st.caption(f'{tf} RSI POST: OK · lote {ri["processed"]} · pendientes {ri["pending"]}')
    except (redis.RedisError,ValueError) as exc:
        st.warning(f'No se pudo verificar estado en vivo: {exc}')
    path=registry_path()
    if not path.exists(): st.info('Todavía no existe la base V3.1. Reiniciar el motor y comprobar sus logs.'); return
    try:
        with open_registry(path) as conn:
            count,first,last=conn.execute('SELECT COUNT(*),MIN(first_seen_ms),MAX(first_seen_ms) FROM events').fetchone()
            c1,c2,c3=st.columns(3); c1.metric('Candidatos únicos',count); c2.metric('Base + WAL',f'{sum(p.stat().st_size for p in (path,path.with_name(path.name+"-wal"),path.with_name(path.name+"-shm")) if p.exists())/1024**2:.1f} MB'); c3.metric('Última detección',stamp(last)[11:19] if last is not None else '—')
            from dashboard.views.rsi_market_behavior_view import render_coverage, render_behavior
            render_coverage(conn)
            if first is None: st.info('Registro inicializado; sin eventos todavía.'); return
            st.caption(f'Primera observación registrada: {stamp(first)} · Última: {stamp(last)}. Los períodos sin servicio pueden contener huecos.')
            today=datetime.now(timezone.utc).date(); first_day=datetime.fromtimestamp(first/1000,timezone.utc).date(); last_day=datetime.fromtimestamp(last/1000,timezone.utc).date()
            a,b,c,d=st.columns(4)
            start=a.date_input('Desde (detección UTC)',value=max(first_day,today-timedelta(days=1)),key='rsi_reg_from')
            end=b.date_input('Hasta (inclusive UTC)',value=max(today,last_day),key='rsi_reg_to')
            tf=c.selectbox('Timeframe',['Todos',*TF_MS],key='rsi_reg_tf'); period=d.selectbox('RSI',PERIODS,key='rsi_reg_p')
            a,b,c=st.columns(3); low=a.number_input('Sobreventa',1,39,15 if period==6 else 30,key=f'rsi_reg_low_{period}'); high=b.number_input('Sobrecompra',61,99,85 if period==6 else 70,key=f'rsi_reg_high_{period}'); symbol=c.text_input('Símbolo',key='rsi_reg_symbol').strip().upper()
            kinds=st.multiselect('Mecanismo',list(KINDS),default=list(KINDS),format_func=KINDS.get,key='rsi_reg_kind')
            a,b=st.columns(2); extreme=a.checkbox('Solo extremos RSI',value=True,key='rsi_reg_extreme'); require_all=b.checkbox('Todos los pivotes extremos',key='rsi_reg_all',disabled=not extreme)
            if start>end: st.error('El inicio debe ser anterior o igual al fin.'); return
            start_ms=int(datetime.combine(start,datetime.min.time(),timezone.utc).timestamp()*1000); end_ms=int(datetime.combine(end+timedelta(days=1),datetime.min.time(),timezone.utc).timestamp()*1000)
            args=dict(tf=None if tf=='Todos' else tf,period=period,kinds=kinds,symbol=symbol,low=low,high=high,extreme=extreme,require_all=require_all)
            if st.radio('Vista del registro',['Event Registry','Structural Behavior Explorer'],horizontal=True,key='rsi_reg_mode')=='Structural Behavior Explorer':
                render_behavior(conn,start_ms,end_ms,args)
                return
            if st.checkbox('Mostrar estadísticas POST (todos los candidatos de fecha/TF/RSI)',value=False,key='rsi_post_stats'):
                st.caption('Cohortes separadas por mecanismo y tipo de observación. No aplica los filtros de símbolo, extremos ni selección de mecanismo de la tabla. Retornos descriptivos, sin costes ni ejecución.')
                h=st.selectbox('Horizonte POST (velas)',HORIZONS,key='rsi_post_stats_h')
                stats=aggregate(conn,start_ms,end_ms,args['tf'],period,None,h)
                if stats:
                    st.dataframe(pd.DataFrame(stats).round(3),hide_index=True,width='stretch')
                    st.caption('Evaluados = horizonte completo; no evaluados incluyen pendientes, huecos e incompletos. Positive_pct: porcentaje con retorno direccional > 0 entre evaluados.')
                else: st.info('Todavía no hay estadísticas POST.')
            total,rows=search(conn,start_ms,end_ms,**args)
            st.caption(f'{total} candidatos coinciden con los filtros. Se guarda toda la geometría V3, aunque no supere los umbrales elegidos.')
            if not total: return
            pages=(total+99)//100
            page=int(st.number_input('Página (100 eventos)',min_value=1,max_value=pages,value=1,key=f'rsi_reg_page_{pages}'))-1
            if page: total,rows=search(conn,start_ms,end_ms,**args,page=page)
            if not rows: st.info('Página sin eventos. Actualizá el registro.'); return
            table=pd.DataFrame(rows); table['kind']=table.kind.map(KINDS)
            for col in ('confirmed_ms','first_seen_ms','observed_close_ms'): table[col]=table[col].map(stamp)
            st.dataframe(table.drop(columns=['event_id']).round(3),hide_index=True,width='stretch',height=370)
            st.download_button('CSV de esta página',table.to_csv(index=False).encode(),'rsi_registry_page.csv','text/csv',key='rsi_reg_csv')
            if st.checkbox('Auditar calidad PRE de esta página (máximo 100)',False,key='rsi_quality_page'):
                from engine.live.data.rsi_market_quality import quality
                audits=[]
                for r in rows:
                    try:
                        item=get_event(conn,r['event_id'])
                        if item is None: raise ValueError('Evento no disponible')
                        audits.append(dict(event_id=r['event_id'],symbol=r['symbol'],tf=r['tf'],period=r['period'],kind=r['kind'],discovery=item['discovery'],**quality(item['event'],item['evidence'],low,high)['summary']))
                    except (ValueError,KeyError) as exc:
                        audits.append(dict(event_id=r['event_id'],symbol=r['symbol'],tf=r['tf'],period=r['period'],kind=r['kind'],audit_error=str(exc)))
                audit_table=pd.DataFrame(audits)
                st.dataframe(audit_table.round(4),hide_index=True,width='stretch',height=320)
                st.download_button('CSV calidad PRE de esta página',audit_table.to_csv(index=False).encode(),'rsi_quality_page.csv','text/csv',key='rsi_quality_page_csv')
                st.caption('Solo la página filtrada; no es una estadística global ni una selección por resultados POST.')
            by_id={r['event_id']:r for r in rows}; ids=list(by_id)
            if st.session_state.get('rsi_reg_event') not in by_id: st.session_state['rsi_reg_event']=ids[0]
            selected=st.selectbox('Inspeccionar evento histórico',ids,format_func=lambda k:f'{by_id[k]["symbol"]} · {by_id[k]["tf"]} · {KINDS[by_id[k]["kind"]]} · {stamp(by_id[k]["confirmed_ms"])}',key='rsi_reg_event')
            payload=get_event(conn,selected)
            show_post=st.checkbox('Mostrar POST del evento',value=False,key=f'rsi_show_post_{selected}')
            tracking,post,results=read_post(conn,selected) if show_post else (None,[],[])
            origin='PENDING'
            if show_post:
                from engine.live.data.rsi_market_post_rsi import read_followup
                origin,series=read_followup(conn,selected,post)
                post=series+post[len(series):]
        e=payload['event']; ctx=payload['observation_context']
        st.caption(f'Confirmación: {stamp(e["confirmed_ms"])} · Primera observación: {stamp(payload["first_seen_ms"])} · Cierre observado: {stamp(payload["observed_close_ms"])}')
        if payload['discovery']=='LATE_OBSERVATION': st.warning('Observación tardía: no equivale a haber detectado el evento en vivo al confirmarse.')
        cols=st.columns(3)
        for col,label,val in zip(cols,['RSI mercado al observar','RSI activo al observar','Percentil al observar'],[ctx['market_rsi'],ctx['symbol_rsi'],ctx['percentile']]): col.metric(label,'—' if val is None else f'{val:.2f}')
        st.caption(f'Contexto del cierre observado, no necesariamente de confirmación · cobertura {ctx["market_valid"]}/{ctx["expected"]} · detector V3')
        plot_event(payload,low,high,post if show_post else None,post_origin=origin)
        if show_post:
            st.caption('POST: velas cerradas consecutivas desde la confirmación. RSI POST continuado cuando hay estado verificable; el RSI PRE es el original. Referencia = cierre de confirmación, no precio ejecutable. Eventos tardíos son descriptivos.')
            if tracking is None: st.info('Seguimiento aún no inicializado.')
            else:
                st.write(f'Estado: {tracking["state"]} · {tracking["contiguous"]}/120 velas consecutivas · precio de referencia {tracking["reference"]:.8g}')
                if results: st.dataframe(pd.DataFrame(results).round(4),hide_index=True,width='stretch')
                else: st.info('Todavía no se completó el primer horizonte de 5 velas.')
                st.download_button('JSON POST del evento',json.dumps(dict(tracking=tracking,bars=post,metrics=results,rsi_origin=origin),ensure_ascii=False,indent=2).encode(),'rsi_event_post.json','application/json',key='rsi_post_json')
        st.download_button('JSON del evento + evidencia',json.dumps(payload,ensure_ascii=False,indent=2).encode(),'rsi_event.json','application/json',key='rsi_reg_json')
        st.caption('La línea amarilla indica confirmación. El gráfico usa la evidencia original registrada, sin recalcular RSI ni consultar Redis. El POST solo se muestra al activarlo.')
    except (sqlite3.Error,OSError,ValueError,KeyError) as exc:
        st.error(f'No se pudo consultar el registro: {exc}')
