"""Shared data helpers for the pages."""
from __future__ import annotations

from pathlib import Path

import folium
import geopandas as gpd
import pandas as pd
import streamlit as st

DATA = Path(__file__).parent / "data"
OWNERS = DATA / "owners.parquet"  # optional, local-only (see fetch_owners.py); never committed

BASEMAPS = {
    "Topographic": ("https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png", "© OpenTopoMap, © OpenStreetMap contributors"),
    "Satellite": ("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
                  "Esri World Imagery"),
    "Street": ("OpenStreetMap", None),
}


def norm_id(s: pd.Series) -> pd.Series:
    return s.fillna("").astype(str).str.upper().str.split().str.join(" ")


@st.cache_resource
def owner_lookup() -> pd.Series | None:
    """FIPS|PARCELID -> owner name, or None when the local owners file is absent."""
    if not OWNERS.exists():
        return None
    own = pd.read_parquet(OWNERS)
    own = own.assign(_k=own["FIPS"].astype(str) + "|" + norm_id(own["PARCELID"]))
    return own.drop_duplicates("_k").set_index("_k")["OWNER"]


def attach_owners(df: pd.DataFrame) -> pd.DataFrame:
    lk = owner_lookup()
    if lk is not None:
        key = df["FIPS"].astype(str) + "|" + norm_id(df["PARCELID"])
        df["OWNER"] = key.map(lk).fillna("")
    return df


@st.cache_resource
def federal_land() -> gpd.GeoDataFrame | None:
    p = DATA / "federal_land.parquet"
    return gpd.read_parquet(p) if p.exists() else None


def add_federal_layer(m: folium.Map) -> None:
    fed = federal_land()
    if fed is None:
        return
    folium.GeoJson(
        fed, name="Federal land (NF / NPS)",
        style_function=lambda f: {"color": "#166534", "weight": 1, "fillColor": "#22c55e", "fillOpacity": 0.15,
                                  "dashArray": "3 3"},
        tooltip=folium.GeoJsonTooltip(["name"], aliases=["Federal land"]),
    ).add_to(m)
