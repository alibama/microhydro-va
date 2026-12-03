"""Small-wind page — run via app.py."""
from __future__ import annotations

import branca.colormap as cm
import folium
import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
import streamlit as st
from streamlit_folium import st_folium

from common import BASEMAPS, DATA, add_federal_layer, attach_owners, federal_land, owner_lookup
from wind import PRESETS, annual_energy, hub_weibull, mean_speed, power_curve

# ---------------------------------------------------------------- data ----
@st.cache_resource(show_spinner="Loading wind grid and parcels…")
def load():
    if not (DATA / "wind.npz").exists() or not (DATA / "wind_parcels.parquet").exists():
        return None
    w = dict(np.load(DATA / "wind.npz"))
    counties = gpd.read_parquet(DATA / "counties.parquet")
    parcels = gpd.read_parquet(DATA / "wind_parcels.parquet")
    a, _, c, _, e, f = w["transform"]
    ny, nx = w["A50"].shape
    xs = c + a * (np.arange(nx) + 0.5)
    ys = f + e * (np.arange(ny) + 0.5)
    X, Y = np.meshgrid(xs, ys)
    county_of_cell = np.full(nx * ny, "", dtype=object)
    for _, r in counties.iterrows():
        county_of_cell[shapely.contains_xy(r.geometry, X.ravel(), Y.ravel())] = r["NAME"]
    # flag parcels on federal land
    fed = federal_land()
    parcels["federal"] = False
    if fed is not None:
        has = parcels.geometry.notna()
        rp = parcels.loc[has].geometry.representative_point()
        parcels.loc[has, "federal"] = shapely.contains_xy(fed.union_all(), rp.x.values, rp.y.values)
    parcels = attach_owners(parcels)
    bounds = [[f + e * ny, c], [f, c + a * nx]]  # [[south, west], [north, east]]
    return w, counties, parcels, county_of_cell.reshape(ny, nx), bounds


@st.cache_data(show_spinner="Running the turbine over every 250 m cell…")
def run_grid(rated_kw, rotor_m, hub_m, cut_in, cut_out, losses):
    w = load()[0]
    A, k = hub_weibull(w, hub_m)
    curve = power_curve(rated_kw, rotor_m, cut_in, cut_out)
    aep = annual_energy(A, k, curve, losses=losses).reshape(A.shape)
    vmean = mean_speed(A, k)
    return vmean.astype("float32"), aep.astype("float32")


loaded = load()
if loaded is None:
    st.error("Wind data not built yet. Run:  `pip install rasterio && python build_wind.py`")
    st.stop()
w, counties, parcels, county_of_cell, bounds = loaded
HAS_OWNERS = owner_lookup() is not None

# ------------------------------------------------------------- sidebar ----
sb = st.sidebar
sb.title("Small-wind screening")
county_sel = sb.multiselect("Counties", ["Albemarle County", "Nelson County"],
                            default=["Albemarle County", "Nelson County"], key="w_counties")

sb.subheader("Turbine")
preset = sb.selectbox("Size class", list(PRESETS), index=0)
p = PRESETS[preset]
with sb.expander("Adjust turbine"):
    rated = st.number_input("Rated power (kW)", 1.0, 500.0, float(p["rated_kw"]), step=1.0, key=f"r_{preset}")
    rotor = st.number_input("Rotor diameter (m)", 2.0, 40.0, float(p["rotor_m"]), step=0.5, key=f"d_{preset}")
    cut_in = st.number_input("Cut-in speed (m/s)", 1.0, 6.0, float(p["cut_in"]), step=0.5, key=f"ci_{preset}")
hub = sb.slider("Hub (tower) height (m)", 15, 60, int(p["hub_m"]), step=1, key=f"h_{preset}",
                help="Rule of thumb: the rotor's lowest point should be ≥ 10 m above anything within 150 m — "
                     "trees here are often 25–30 m tall.")
losses = sb.slider("Losses (availability, turbulence, icing)", 0.05, 0.40, 0.15, step=0.05)

sb.subheader("Show parcels where")
min_cf = sb.slider("Capacity factor at least", 0.05, 0.40, 0.18, step=0.01,
                   help="Annual energy ÷ (rated power × 8,766 h). Small wind is rarely worth it below ~15–20%.")
excl_fed = sb.checkbox("Exclude federal land", value=True)
min_acres = sb.number_input("Minimum parcel size (acres)", 0.0, 500.0, 2.0, step=1.0,
                            help="Towers need fall-zone setbacks — roughly the tower height to every property line.")

sb.subheader("Map")
layer = sb.radio("Shade map by", ["Mean wind at hub (m/s)", "Capacity factor"], horizontal=False)
basemap = sb.selectbox("Basemap", list(BASEMAPS), key="w_basemap")
show_fed = sb.checkbox("Federal land outline", value=True, key="w_fed")

if not county_sel:
    st.warning("Pick at least one county.")
    st.stop()

vmean, aep = run_grid(rated, rotor, hub, cut_in, p["cut_out"], losses)
cf = aep / (rated * 8766.0)

# ------------------------------------------------------------ parcels ----
pw = parcels[parcels["LOCALITY"].isin(county_sel)].copy()
pw["hub_wind_ms"] = vmean.ravel()[pw["cell"]].round(2)
pw["annual_kwh"] = aep.ravel()[pw["cell"]].round(-1)
pw["capacity_factor"] = (pw["annual_kwh"] / (rated * 8766.0)).round(3)
hits = pw[(pw["capacity_factor"] >= min_cf) & pw.geometry.notna() & (pw["acres"] >= min_acres)]
if excl_fed:
    hits = hits[~hits["federal"]]
hits = hits.sort_values("annual_kwh", ascending=False)

# ---------------------------------------------------------------- body ----
st.title("Where could a small wind turbine pay off?")
st.caption(
    f"{preset.split(' (')[0]} turbine: {rated:g} kW, {rotor:g} m rotor on a {hub} m tower. Wind from the Global Wind "
    "Atlas v4 (≈250 m grid, Weibull statistics), scaled to hub height. Parcels are rated by their windiest cell."
)

in_sel = np.isin(county_of_cell, county_sel)
c1, c2, c3, c4 = st.columns(4)
c1.metric("Median hub-height wind", f"{np.nanmedian(vmean[in_sel]):.1f} m/s")
c2.metric("Windiest 1% of land", f"≥ {np.nanpercentile(vmean[in_sel], 99):.1f} m/s")
c3.metric(f"Parcels with CF ≥ {min_cf:.0%}", f"{len(hits):,}")
c4.metric("Best parcel", f"{hits['annual_kwh'].max() / 1000:,.0f} MWh/yr" if len(hits) else "—")

tab_map, tab_parcels, tab_guide = st.tabs(["Map", "Parcels", "What matters for small wind"])

with tab_map:
    sel_b = counties[counties["NAME"].isin(county_sel)].total_bounds
    m = folium.Map(tiles=None, control_scale=True)
    t = BASEMAPS[basemap]
    folium.TileLayer(t[0], attr=t[1], name=basemap, max_zoom=17).add_to(m)
    m.fit_bounds([[sel_b[1], sel_b[0]], [sel_b[3], sel_b[2]]])

    if layer.startswith("Mean"):
        vals, lo, hi, cap = vmean, 2.5, 7.0, f"Mean wind at {hub} m (m/s)"
    else:
        vals, lo, hi, cap = cf, 0.0, 0.35, "Capacity factor"
    cmap = cm.LinearColormap(["#f7fbff", "#9ecae1", "#4292c6", "#08519c", "#3f007d"], vmin=lo, vmax=hi, caption=cap)
    stops = np.array([[247, 251, 255], [158, 202, 225], [66, 146, 198], [8, 81, 156], [63, 0, 125]], float)
    x = np.clip((np.nan_to_num(vals, nan=lo) - lo) / (hi - lo), 0, 1) * (len(stops) - 1)
    i0 = np.floor(x).astype(int).clip(0, len(stops) - 2)
    fr = (x - i0)[..., None]
    rgb = stops[i0] * (1 - fr) + stops[i0 + 1] * fr
    # fade low values out so the basemap shows through calm areas
    alpha = np.where(in_sel & np.isfinite(vals), 30 + 190 * (x / (len(stops) - 1)), 0)[..., None]
    img = np.concatenate([rgb, alpha], axis=-1).astype("uint8")
    folium.raster_layers.ImageOverlay(img, bounds=bounds, mercator_project=True, name="Wind resource",
                                      opacity=1.0).add_to(m)

    folium.GeoJson(
        counties[counties["NAME"].isin(county_sel)][["NAME", "geometry"]], name="County lines",
        style_function=lambda f: {"color": "#333", "weight": 2, "fill": False, "dashArray": "6 4"},
    ).add_to(m)
    if show_fed:
        add_federal_layer(m)

    if len(hits):
        own = ["OWNER"] if HAS_OWNERS else []
        show = hits.head(1500)[["LOCALITY", "PARCELID"] + own + ["acres", "hub_wind_ms", "annual_kwh",
                                                                 "capacity_factor", "geometry"]]
        folium.GeoJson(
            show, name="Qualifying parcels",
            style_function=lambda f: {"color": "#b45309", "weight": 1.5, "fillColor": "#f59e0b", "fillOpacity": 0.3},
            tooltip=folium.GeoJsonTooltip(
                ["LOCALITY", "PARCELID"] + own + ["acres", "hub_wind_ms", "annual_kwh", "capacity_factor"],
                aliases=["County", "Parcel ID"] + (["Owner"] if HAS_OWNERS else [])
                + ["Acres", "Best mean wind at hub (m/s)", "kWh / year", "Capacity factor"],
            ),
        ).add_to(m)
        if len(hits) > 1500:
            st.caption(f"Map shows the top 1,500 of {len(hits):,} parcels; the Parcels tab lists all.")
    cmap.add_to(m)
    folium.LayerControl(collapsed=True).add_to(m)
    st_folium(m, use_container_width=True, height=720, returned_objects=[], key="wind_map")

with tab_parcels:
    if len(hits):
        cols = ["LOCALITY", "PARCELID"] + (["OWNER"] if HAS_OWNERS else []) + [
            "acres", "hub_wind_ms", "annual_kwh", "capacity_factor", "federal"]
        tbl = hits[cols].copy()
        rp = hits.geometry.representative_point()
        tbl["lat"], tbl["lon"] = rp.y.round(5), rp.x.round(5)
        st.dataframe(tbl, hide_index=True, width="stretch",
                     column_config={"capacity_factor": st.column_config.NumberColumn(format="percent")})
        st.download_button("Download parcels (CSV)", tbl.to_csv(index=False), "small_wind_parcels.csv", "text/csv")
    else:
        st.info("No parcels meet these settings. Try a taller tower, a larger rotor, or a lower capacity factor.")

with tab_guide:
    st.markdown(f"""
### What matters most, in order

1. **Mean wind speed at hub height.** Power goes with the **cube** of wind speed, so 6 m/s carries about 1.7× the
   energy of 5 m/s. The US DOE treats about 4.5–5 m/s (10–11 mph) annual mean as a practical minimum for small wind.
   Most of Albemarle and Nelson is 3–4.5 m/s at small-turbine heights. That's why only ridgelines light up.
2. **Tower height and clearance.** Trees here reach 25–30 m. Below the canopy, wind is slow and turbulent, which
   costs energy and wears out the turbine. Put the rotor well above everything within ~150 m. Taller towers are the
   cheapest way to buy more energy.
3. **Exposure.** Open ridge crests and saddles facing the prevailing W–NW winter wind are best. A 250 m grid can't
   see a single knob, a gap or a tree line, so measure on site: a year of anemometer data at hub height, or at least
   a few months checked against a nearby airport such as CHO or LYH.
4. **Rotor swept area, more than the nameplate kW.** At low wind speeds a bigger rotor beats a bigger generator.
   Compare turbines on the energy they'd produce at {np.nanmedian(vmean[in_sel]):.1f}–6 m/s, not on rated kW
   (which is usually quoted at 11–12 m/s).
5. **Variability (Weibull k).** For the same mean, a lower k means more strong-wind hours, and those carry most of
   the energy. The model accounts for this.
6. **Practical constraints.**
   - Fall-zone setbacks, typically tower height plus blade length.
   - County height limits and special-use permits: both counties regulate towers, and ridgelines get extra scrutiny.
   - FAA notice for structures taller than 200 ft, and closer to airports.
   - Interconnection with Dominion, CVEC or AEP net metering.
   - Neighbors, and viewsheds such as the Blue Ridge Parkway and the Appalachian Trail.

### Honest bottom line for this area
Away from the Blue Ridge crest, small wind usually loses to solar PV on cost per kWh, often by 2–4×. Most of the
crest is National Forest or National Park land. The candidates that remain are private ridge-top and high-saddle
parcels, mostly on the Nelson side and in western Albemarle.

### Method
Global Wind Atlas v4 gives Weibull A and k at 50 and 100 m. Its 10 m layer is unusable here because it sits inside
the forest canopy. Hub-height A is scaled from 50 m using each cell's 50→100 m shear exponent (power law, clamped to
0.10–0.45). Energy integrates a generic turbine curve, min(rated, ½ρAC<sub>p</sub>v³) with C<sub>p</sub> = 0.32,
over each cell's Weibull distribution, minus {losses:.0%} losses.
""", unsafe_allow_html=True)
