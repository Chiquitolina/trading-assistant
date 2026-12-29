import streamlit as st
from components.ui import setup,table
s=setup('Cobertura y procedencia','Manifiesto de noviembre 2026, sin descargas externas en el dashboard.')
c=s.read('coverage');a,b,d=st.columns(3);a.metric('Archivos verificados',int(c.status.eq('verified').sum()));b.metric('Velas 1m reportadas',f'{int(c.rows.sum()):,}');d.metric('Velas 15m incluidas',s.manifest['candles']['rows'])
st.warning('Los archivos crudos de 1m no están incluidos. Los checksums del proveedor son los reportados por el piloto; no se redescargaron.')
table(c,'cobertura')
st.subheader('Catálogo completo vs elegibilidad')
table(s.read('instrument_catalog'),'catalogo')
table(s.read('asset_types'),'tipos_activos_elegibles')
table(s.read('resample_audit'),'auditoria_resample')
st.json(s.manifest,expanded=False)
