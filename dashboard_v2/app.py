import streamlit as st
st.set_page_config(page_title='QUANT 2.0',page_icon='📊',layout='wide',initial_sidebar_state='expanded')
pages={
 'Observatory':[st.Page('pages/overview.py',title='Panorama',default=True),st.Page('pages/calendar.py',title='Calendario'),st.Page('pages/day.py',title='Inspector diario'),st.Page('pages/asset.py',title='Inspector por activo')],
 'Market Behavior Lab':[st.Page('pages/barriers.py',title='Matriz de barreras'),st.Page('pages/statistics.py',title='Estadísticas'),st.Page('pages/replay.py',title='Replay causal')],
 'Data & audit':[st.Page('pages/quality.py',title='Cobertura y procedencia')]
}
st.navigation(pages).run()
