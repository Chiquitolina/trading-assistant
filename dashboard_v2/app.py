import streamlit as st
st.set_page_config(page_title='QUANT 2.0',page_icon='📊',layout='wide',initial_sidebar_state='expanded')
pages={
 'Observatory':[st.Page('pages/overview.py',title='Panorama',default=True),st.Page('pages/calendar.py',title='Calendario'),st.Page('pages/day.py',title='Inspector diario'),st.Page('pages/asset.py',title='Inspector por activo')],
 'Market Behavior Lab':[st.Page('pages/barriers.py',title='Matriz de barreras'),st.Page('pages/statistics.py',title='Estadísticas'),st.Page('pages/replay.py',title='Replay causal')],
 'V1.3 Research':[st.Page('pages/v13_explorer.py',title='Conditional Explorer'),st.Page('pages/v13_research.py',title='Market Flow & Research'),st.Page('pages/v13_replay.py',title='Replay causal 1m')],
 'V1.4 Validation':[st.Page('pages/v14_validation.py',title='Validación independiente')],
 'Data & audit':[st.Page('pages/quality.py',title='Cobertura y procedencia')]
}
st.navigation(pages).run()
