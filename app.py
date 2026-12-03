"""Renewable-energy screening maps — Albemarle & Nelson Counties, VA.

    streamlit run app.py
"""
import streamlit as st

st.set_page_config(page_title="Albemarle & Nelson renewable screening", layout="wide")

pg = st.navigation([
    st.Page("page_hydro.py", title="Micro-hydro", icon="💧", default=True),
    st.Page("page_solar.py", title="Ground-mount solar", icon="☀️"),
    st.Page("page_wind.py", title="Small wind", icon="🌬️"),
    st.Page("page_other.py", title="Other options & quarry water", icon="🔋"),
])
pg.run()
