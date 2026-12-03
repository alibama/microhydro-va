"""Ground-mount solar page — run via app.py."""
from __future__ import annotations

import branca.colormap as cm
import folium
import geopandas as gpd
import numpy as np
import streamlit as st
from streamlit_folium import st_folium

from common import BASEMAPS, DATA, add_federal_layer, attach_owners, owner_lookup

CLASS_COLS = {"flat": "Flat (<3%)", "s_3_8": "South 3–8%", "ew_3_8": "E/W 3–8%",
              "s_8_15": "South 8–15%", "ew_8_15": "E/W 8–15%"}


@st.cache_resource(show_spinner="Loading solar suitability…")
def load():
    need = ["solar_parcels.parquet", "solar_overlay.npz", "grid_lines.parquet", "substations.parquet"]
    if not all((DATA / n).exists() for n in need):
        return None
    parcels = attach_owners(gpd.read_parquet(DATA / "solar_parcels.parquet"))
    ov = np.load(DATA / "solar_overlay.npz")
    lines = gpd.read_parquet(DATA / "grid_lines.parquet")
    lines["geometry"] = lines.geometry.simplify(0.0003)
    subs = gpd.read_parquet(DATA / "substations.parquet")
    counties = gpd.read_parquet(DATA / "counties.parquet")
    # colourised overlay: 1 flat/gentle south, 2 steeper south, 3 east/west
    cls = ov["cls"]
    pal = np.array([[0, 0, 0, 0], [234, 88, 12, 175], [251, 146, 60, 150], [250, 204, 21, 130]], dtype="uint8")
    img = pal[cls]
    w, s, e, n = ov["bounds"]
    return parcels, img, [[s, w], [n, e]], lines, subs, counties


loaded = load()
if loaded is None:
    st.error("Solar data not built yet. Run:  `pip install rasterio && python build_solar.py`")
    st.stop()
parcels, img, img_bounds, lines, subs, counties = loaded
HAS_OWNERS = owner_lookup() is not None

# ------------------------------------------------------------- sidebar ----
sb = st.sidebar
sb.title("Ground-mount solar")
county_sel = sb.multiselect("Counties", ["Albemarle County", "Nelson County"],
                            default=["Albemarle County", "Nelson County"], key="s_counties")

sb.subheader("Project scale")
scale = sb.radio("Looking for", ["Farm / community (0.25–5 MW)", "Utility-scale (5 MW +)", "Any size"],
                 help="Community-scale arrays connect to ordinary distribution lines; utility-scale needs a "
                      "transmission line or substation nearby.")
default_min = {"Farm": 2.0, "Util": 30.0, "Any ": 2.0}[scale[:4]]
min_acres = sb.number_input("Minimum usable acres on the parcel", 1.0, 2000.0, default_min, step=1.0,
                            key=f"minac_{scale}")

sb.subheader("What land counts")
max_slope = sb.radio("Steepest slope", ["8%", "15%"], horizontal=True,
                     help="Racking gets more expensive past ~8–10%, and grading triggers stormwater rules.")
use_ew = sb.checkbox("Include east/west-facing slopes", value=True,
                     help="E/W slopes produce ~3–6% less than south; north slopes are excluded.")
excl_fed = sb.checkbox("Exclude federal land", value=True, key="s_fed_ex")

sb.subheader("Grid access")
if scale.startswith("Utility"):
    max_line = sb.slider("Max distance to transmission line (km)", 0.5, 10.0, 2.0, step=0.5)
    max_sub = sb.slider("…or to a substation (km)", 0.5, 15.0, 3.0, step=0.5)
else:
    max_line, max_sub = None, sb.slider("Max distance to a substation (km, 0 = ignore)", 0.0, 20.0, 0.0, step=0.5,
                                        help="Small arrays usually tie into a nearby 3-phase distribution line, "
                                             "which isn't mapped. Substation distance is a rough proxy.")

sb.subheader("Yield assumptions")
kw_per_acre = sb.slider("kW (DC) per usable acre", 120, 300, 200, step=10,
                        help="~5 acres per MW-DC is typical for fixed-tilt arrays with roads and setbacks.")
yield_kwh = sb.slider("kWh per kW-DC per year", 1100, 1500, 1300, step=25,
                      help="Central Virginia, fixed tilt: ~1,250–1,400.")

sb.subheader("Map")
basemap = sb.selectbox("Basemap", list(BASEMAPS), index=1, key="s_basemap")
show_overlay = sb.checkbox("Open-land suitability shading", value=True)
show_grid = sb.checkbox("Transmission lines & substations", value=True)
show_fed = sb.checkbox("Federal land outline", value=True, key="s_fed")

if not county_sel:
    st.warning("Pick at least one county.")
    st.stop()

# ----------------------------------------------------------- filtering ----
cols = ["flat", "s_3_8"] + (["ew_3_8"] if use_ew else [])
if max_slope == "15%":
    cols += ["s_8_15"] + (["ew_8_15"] if use_ew else [])
p = parcels[parcels["LOCALITY"].isin(county_sel)].copy()
p["usable_acres"] = p[cols].sum(axis=1).round(1)
p["mw_dc"] = (p["usable_acres"] * kw_per_acre / 1000).round(2)
p["mwh_yr"] = (p["mw_dc"] * yield_kwh).round(-1)
hits = p[p["usable_acres"] >= min_acres]
if excl_fed:
    hits = hits[~hits["federal"]]
if scale.startswith("Farm"):
    hits = hits[hits["mw_dc"] >= 0.25]
if max_line is not None:
    hits = hits[(hits["km_line"] <= max_line) | (hits["km_sub"] <= max_sub)]
elif max_sub:
    hits = hits[hits["km_sub"] <= max_sub]
hits = hits.sort_values("usable_acres", ascending=False)

# ---------------------------------------------------------------- body ----
st.title("Where could ground-mount solar go?")
st.caption("Open land (pasture, crops, shrub, bare ground — no tree clearing) on slopes gentle enough to build on and "
           "not facing north, summed for every tax parcel. Elevation: USGS 3DEP 30 m. Land cover: ESA WorldCover "
           "2021 (10 m). Transmission: HIFLD. Substations: OpenStreetMap.")
c1, c2, c3, c4 = st.columns(4)
c1.metric("Parcels that qualify", f"{len(hits):,}")
c2.metric("Usable open acres", f"{hits['usable_acres'].sum():,.0f}")
c3.metric("Potential capacity", f"{hits['mw_dc'].sum():,.0f} MW-DC")
c4.metric("Potential output", f"{hits['mwh_yr'].sum() / 1e6:,.2f} TWh/yr",
          help="For scale: Albemarle + Nelson use very roughly 1.5–2 TWh of electricity a year.")

tab_map, tab_parcels, tab_guide = st.tabs(["Map", "Parcels", "What matters for solar"])

with tab_map:
    b = counties[counties["NAME"].isin(county_sel)].total_bounds
    m = folium.Map(tiles=None, control_scale=True)
    t = BASEMAPS[basemap]
    folium.TileLayer(t[0], attr=t[1], name=basemap, max_zoom=18).add_to(m)
    m.fit_bounds([[b[1], b[0]], [b[3], b[2]]])
    if show_overlay:
        folium.raster_layers.ImageOverlay(img, bounds=img_bounds, mercator_project=True,
                                          name="Open, buildable land").add_to(m)
    folium.GeoJson(counties[counties["NAME"].isin(county_sel)][["NAME", "geometry"]], name="County lines",
                   style_function=lambda f: {"color": "#333", "weight": 2, "fill": False, "dashArray": "6 4"}).add_to(m)
    if show_fed:
        add_federal_layer(m)

    if len(hits):
        own = ["OWNER"] if HAS_OWNERS else []
        top = hits.head(1500)
        vmax = max(float(top["mw_dc"].quantile(0.95)), 0.5)
        cmap = cm.LinearColormap(["#fef9c3", "#f97316", "#7c2d12"], vmin=0, vmax=vmax, caption="Potential MW-DC")
        show = top[["LOCALITY", "PARCELID"] + own + ["acres", "usable_acres", "mw_dc", "km_sub", "sub_name",
                                                     "km_line", "geometry"]]
        folium.GeoJson(
            show, name="Qualifying parcels",
            style_function=lambda f: {"color": "#7c2d12", "weight": 1.2,
                                      "fillColor": cmap(min(f["properties"]["mw_dc"], vmax)), "fillOpacity": 0.45},
            tooltip=folium.GeoJsonTooltip(
                ["LOCALITY", "PARCELID"] + own + ["acres", "usable_acres", "mw_dc", "km_sub", "sub_name", "km_line"],
                aliases=["County", "Parcel ID"] + (["Owner"] if HAS_OWNERS else [])
                + ["Parcel acres", "Usable open acres", "Potential MW-DC", "km to substation", "Nearest substation",
                   "km to transmission line"]),
        ).add_to(m)
        cmap.add_to(m)
        if len(hits) > 1500:
            st.caption(f"Map shows the 1,500 largest of {len(hits):,} qualifying parcels; the Parcels tab lists all.")

    if show_grid:
        folium.GeoJson(lines.assign(kv=lines["kv"].fillna(-1)), name="Transmission lines",
                       style_function=lambda f: {"color": "#7e22ce", "weight": 3 if f["properties"]["kv"] >= 200 else 2,
                                                 "opacity": 0.8},
                       tooltip=folium.GeoJsonTooltip(["kv", "OWNER"], aliases=["kV (-1 = unknown)", "Owner"])).add_to(m)
        fg = folium.FeatureGroup(name="Substations")
        for r in subs.itertuples():
            folium.RegularPolygonMarker((r.lat, r.lon), number_of_sides=4, radius=6, color="#111", weight=1,
                                        fill_color="#a855f7", fill_opacity=1,
                                        tooltip=f"{r.name or 'Substation'} ({r.kind or 'type unknown'}"
                                                f"{', ' + r.voltage + ' V' if r.voltage else ''})").add_to(fg)
        fg.add_to(m)
    folium.LayerControl(collapsed=True).add_to(m)
    st_folium(m, use_container_width=True, height=720, returned_objects=[], key="solar_map")
    st.caption("Shading: dark orange = flat or gentle south-facing open land, light orange = steeper south, "
               "yellow = east/west. Purple = transmission lines and substations.")

with tab_parcels:
    if len(hits):
        tcols = ["LOCALITY", "PARCELID"] + (["OWNER"] if HAS_OWNERS else []) + [
            "acres", "usable_acres", "mw_dc", "mwh_yr", "forest"] + list(CLASS_COLS) + [
            "km_sub", "sub_name", "sub_kind", "km_line", "line_kv", "federal"]
        tbl = hits[tcols].rename(columns={**CLASS_COLS, "forest": "Forest acres"}).copy()
        rp = hits.geometry.representative_point()
        tbl["lat"], tbl["lon"] = rp.y.round(5), rp.x.round(5)
        st.dataframe(tbl, hide_index=True, width="stretch")
        st.download_button("Download parcels (CSV)", tbl.to_csv(index=False), "solar_parcels.csv", "text/csv")
        st.caption("Usable acres are summed across the parcel and may be in several separate patches; check the "
                   "satellite view. Parcel acreage is approximate.")
    else:
        st.info("No parcels meet these settings.")

with tab_guide:
    st.markdown("""
### What matters most for ground-mount solar here

1. **Open, already-cleared land.** Sunshine barely varies across the two counties (about ±3%), so *land* is
   the deciding factor. Pasture and cropland are cheapest to build on. Clearing forest adds cost, erosion and
   stormwater permits, and carbon loss; Virginia law now pushes projects to avoid or offset forest clearing. This map
   counts open land only.
2. **Slope and aspect.** Flat to gentle south-facing ground is ideal. East and west slopes give up a few percent.
   Ground steeper than ~8–10% raises racking and grading costs, and north-facing slopes lose too much output. This
   map excludes slopes over 15%.
3. **Grid connection.** Interconnection is usually the real bottleneck.
   - **Under ~1–3 MW:** often fits on a nearby 3-phase distribution line.
   - **5 MW and up:** needs a substation or transmission line within a few km. Each extra km of new line can cost
     \\$0.5–1M+.
   - Check the utility's **hosting-capacity map** (Dominion, Appalachian Power, or the co-ops such as CVEC) before
     taking anything further. A line can be close and still full.
4. **Size and shape.** Fixed-tilt arrays need about 5–7 acres per MW-AC including roads and setbacks. One compact
   block beats scattered patches.
5. **Zoning and land-use rules.** Both counties regulate solar, typically with special-use permits for larger
   projects, setbacks, screening and decommissioning bonds. Also consider prime farmland, historic districts and
   viewsheds (Blue Ridge Parkway, Monticello and the Southwest Mountains rural historic district).
6. **Floodplains, wetlands and streams.** Not screened here. Check the FEMA flood maps and the National Wetlands
   Inventory.
7. **Agrivoltaics.** Raised or spaced arrays let sheep grazing or pollinator meadows continue underneath. This often
   eases approval on farmland.

### Rooftops
Nearly every unshaded south-, east- or west-facing roof in both counties works for 5–25 kW of solar, and rooftops
need no new land or zoning approval. Rooftops aren't mapped here. Google's Project Sunroof and NREL's PVWatts can
estimate a specific roof.

### Method
- **Grid:** each ~30 m cell gets slope and aspect from the USGS 3DEP 1″ DEM, and is counted as open if ESA
  WorldCover 2021 marks it grassland, cropland, shrub or bare.
- **Usable cells:** open and under 15% slope; on 3% or more slope, facing south (112.5–247.5°) or east/west
  (67.5–112.5°, 247.5–292.5°).
- **Per parcel:** acres of each class are summed inside each VGIN parcel. The nearest transmission line (HIFLD) and
  substation (OpenStreetMap) are measured from the parcel's interior point.
- **Accuracy:** land cover at 10 m misses small tree lines and buildings, so treat usable acres as ±20%.
""")
