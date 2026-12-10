"""PRE differences for the exact exits, costs and execution policy selected."""
import streamlit as st
from engine.live.data.quant_features_confluence_v16 import PATTERNS
from engine.live.data.quant_features_pre_v165 import compare, join_pre


def render_pre(trades, cases, key, metadata):
    if not st.checkbox('Comparar RSI, CVD y Footprint entre ganadoras y perdedoras',key=key+'_open'):
        return
    population = st.radio('Señales a comparar',['Todas las señales','Solo ejecutadas','Solo omitidas'],
                          horizontal=True,key=key+'_pop')
    visible = trades
    if population != 'Todas las señales':
        visible = visible[visible.en_cuenta_secuencial.eq(population=='Solo ejecutadas')]
    if visible.empty:
        st.info('Sin señales en esta población.')
        return
    joined = join_pre(visible,cases,PATTERNS)
    binary,numeric = compare(joined,PATTERNS)
    st.write(f'{len(joined)} señales · {joined.neto_pct.gt(0).sum()} ganadoras · '
             f'{joined.neto_pct.lt(0).sum()} perdedoras · {joined.neto_pct.eq(0).sum()} neutras.')
    st.caption('Se usa el retorno después de costes del escenario elegido. '
               'Desarrollo y comprobación se presentan por separado. '
               'Las señales simultáneas pueden compartir el mismo movimiento de mercado.')
    st.write('Patrones PRE · frecuencia de resultados positivos con y sin patrón')
    st.dataframe(binary.round(3),use_container_width=True)
    st.caption('Los casos desconocidos se cuentan aparte. Un patrón constante dentro de la '
               'estrategia queda sin contraste. Compará también el retorno medio y el tamaño de ambos grupos.')
    st.write('Valores PRE · mediana de ganadoras y perdedoras')
    st.dataframe(numeric.round(3),use_container_width=True)
    st.caption('La última columna indica con qué frecuencia el valor es mayor en una ganadora '
               'que en una perdedora. El 50 % indica ausencia de preferencia de orden. '
               'Una asociación observada en este histórico requiere comprobarse en fechas nuevas.')
    for title,frame,filename in [('patrones',binary,'patrones_pre.csv'),
                                  ('valores',numeric,'valores_pre.csv'),
                                  ('señales con atributos PRE',joined,'senales_con_pre.csv')]:
        enriched = frame.assign(poblacion=population,**metadata)
        st.download_button('Exportar '+title,enriched.to_csv(index=False).encode('utf-8-sig'),filename,
                           key=key+'_'+filename)
