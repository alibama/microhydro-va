"""Micro-hydro site screening map — Albemarle & Nelson Counties, VA.

    streamlit run app.py
"""
from __future__ import annotations

from pathlib import Path

import branca.colormap as cm
import folium
import geopandas as gpd
import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

from hydro import UTM, build_pieces, find_sites, site_parcels

DATA = Path(__file__).parent / "data"
OWNERS = DATA / "owners.parquet"  # optional, local-only (see fetch_owners.py); never committed


def norm_id(s: pd.Series) -> pd.Series:
    return s.fillna("").astype(str).str.upper().str.split().str.join(" ")

st.set_page_config(page_title="Micro-hydro screening — Albemarle & Nelson", layout="wide")


# ---------------------------------------------------------------- data ----
@st.cache_resource(show_spinner="Loading streams, parcels and county lines…")
def load():
    missing = [p for p in ("counties", "flowlines", "parcels") if not (DATA / f"{p}.parquet").exists()]
    if missing:
        return None
    counties = gpd.read_parquet(DATA / "counties.parquet")
    flowlines = gpd.read_parquet(DATA / "flowlines.parquet")
    parcels_utm = gpd.read_parquet(DATA / "parcels.parquet").to_crs(UTM)
    if OWNERS.exists():
        own = pd.read_parquet(OWNERS)
        own = own.assign(_k=own["FIPS"].astype(str) + "|" + norm_id(own["PARCELID"]))
        own = own.drop_duplicates("_k").set_index("_k")["OWNER"]
        key = parcels_utm["FIPS"].astype(str) + "|" + norm_id(parcels_utm["PARCELID"])
        parcels_utm["OWNER"] = key.map(own).fillna("")
    pieces = build_pieces(flowlines)
    return counties, flowlines, parcels_utm, pieces


@st.cache_data(show_spinner="Screening every stretch of stream…")
def run_screen(params: tuple, counties_sel: tuple):
    counties, _, parcels_utm, pieces = load()
    area = counties[counties["NAME"].isin(counties_sel)].to_crs(UTM).union_all()
    p = dict(params)
    sites = find_sites(pieces, area, **{k: v for k, v in p.items() if k in {
        "max_penstock_m", "efficiency", "divert_frac", "head_loss", "flow_basis",
        "min_kw", "min_head_m", "max_kw"}})
    parc = site_parcels(sites, pieces, parcels_utm, efficiency=p["efficiency"], head_loss=p["head_loss"])
    if "OWNER" in parcels_utm.columns and len(parc):
        parc["OWNER"] = parcels_utm.loc[parc["parcel_idx"], "OWNER"].values
    return sites.drop(columns=["path_pieces"], errors="ignore"), parc


loaded = load()
if loaded is None:
    st.error("Data not downloaded yet. In this folder run:  `python build_data.py`  (one-time, a few minutes).")
    st.stop()
counties, flowlines, parcels_all, _ = loaded
HAS_OWNERS = "OWNER" in parcels_all.columns
OWN = ["OWNER"] if HAS_OWNERS else []

# ------------------------------------------------------------- sidebar ----
sb = st.sidebar
sb.title("Micro-hydro screening")
sb.caption("Albemarle & Nelson Counties, Virginia")

county_sel = sb.multiselect("Counties", ["Albemarle County", "Nelson County"],
                            default=["Albemarle County", "Nelson County"])

sb.subheader("Target size")
kw_range = sb.slider("Site capacity (kW)", 10, 1000, (75, 400), step=5,
                     help="Sites outside this range are hidden. Default brackets ~100 kW.")
min_head = sb.slider("Minimum gross head (m)", 0, 100, 10,
                     help="Filters out low-head river sites that would need a dam rather than a diversion + penstock.")

sb.subheader("Design assumptions")
max_pen = sb.slider("Max penstock / pipeline length (m)", 200, 4000, 1500, step=100,
                    help="Intake-to-powerhouse distance measured along the stream.")
basis = sb.radio("Design flow based on", ["Mean annual flow", "Driest month (firm power)"],
                 help="Firm power sizes the plant to what the stream gives in its lowest month (usually Sep/Oct).")
divert = sb.slider("Share of flow diverted", 0.1, 0.9, 0.5, step=0.05,
                   help="The rest stays in the stream as an environmental bypass flow.")
eff = sb.slider("Water-to-wire efficiency", 0.4, 0.9, 0.65, step=0.05)
loss = sb.slider("Penstock friction loss (% of head)", 0, 30, 10, step=1) / 100

sb.subheader("Map layers")
show_streams = sb.checkbox("All streams (order ≥ 2)", value=True)
show_parcels = sb.checkbox("Parcels crossed by sites", value=True)
basemap = sb.selectbox("Basemap", ["Topographic", "Satellite", "Street"])

if not county_sel:
    st.warning("Pick at least one county.")
    st.stop()

params = (
    ("max_penstock_m", float(max_pen)), ("efficiency", eff), ("divert_frac", divert),
    ("head_loss", loss), ("flow_basis", "mean" if basis.startswith("Mean") else "firm"),
    ("min_kw", float(kw_range[0])), ("max_kw", float(kw_range[1])), ("min_head_m", float(min_head)),
)
sites_utm, parc_utm = run_screen(params, tuple(sorted(county_sel)))
sites = sites_utm.to_crs(4326)
parc = parc_utm.to_crs(4326) if len(parc_utm) else parc_utm

# per-parcel rollup (a parcel can touch several sites)
if len(parc):
    parcel_roll = (parc.drop(columns="geometry")
                   .sort_values("parcel_kw", ascending=False)
                   .groupby("parcel_idx", as_index=False)
                   .agg(LOCALITY=("LOCALITY", "first"), PARCELID=("PARCELID", "first"),
                        **({"OWNER": ("OWNER", "first")} if HAS_OWNERS else {}),
                        acres=("acres", "first"), streams=("stream", lambda s: ", ".join(sorted(set(s)))),
                        sites=("site_id", lambda s: ", ".join(map(str, sorted(set(s))))),
                        best_site_kw=("site_kw", "max"), run_m=("run_m", "sum"),
                        head_on_parcel_m=("head_m", "max"), kw_on_parcel_alone=("parcel_kw", "max"))
                   .sort_values("kw_on_parcel_alone", ascending=False))
else:
    parcel_roll = pd.DataFrame()

# ---------------------------------------------------------------- body ----
st.title("Where could a ~100 kW micro-hydro plant go?")
st.caption(
    "Screening-level estimate from USGS NHDPlus V2 modeled stream flow and 30 m elevation, and VGIN tax parcels. "
    "Every stretch of stream is tested as an intake with a pipeline running downstream; overlapping candidates are "
    "merged so each stretch counts once. Treat results as a shortlist for site visits, not a design."
)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Candidate sites", len(sites))
c2.metric("Parcels touched", len(parcel_roll))
c3.metric("Total capacity", f"{sites['kw'].sum():,.0f} kW" if len(sites) else "—")
c4.metric("Parcels that could host ≥{:.0f} kW alone".format(kw_range[0]),
          int((parcel_roll["kw_on_parcel_alone"] >= kw_range[0]).sum()) if len(parcel_roll) else 0)

tab_map, tab_sites, tab_parcels, tab_method = st.tabs(["Map", "Sites", "Parcels", "Method & caveats"])

with tab_map:
    b = counties[counties["NAME"].isin(county_sel)].total_bounds
    tiles = {
        "Topographic": ("https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png", "© OpenTopoMap, © OpenStreetMap contributors"),
        "Satellite": ("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", "Esri World Imagery"),
        "Street": ("OpenStreetMap", None),
    }[basemap]
    m = folium.Map(tiles=None, control_scale=True)
    folium.TileLayer(tiles[0], attr=tiles[1], name=basemap, max_zoom=17).add_to(m)
    m.fit_bounds([[b[1], b[0]], [b[3], b[2]]])

    folium.GeoJson(
        counties[counties["NAME"].isin(county_sel)][["NAME", "geometry"]],
        name="County lines",
        style_function=lambda f: {"color": "#333", "weight": 2, "fill": False, "dashArray": "6 4"},
    ).add_to(m)

    if show_streams:
        s2 = flowlines[(flowlines["streamorde"] >= 2) & (flowlines["ftype"] != "Coastline")]
        s2 = s2.assign(geometry=s2.geometry.simplify(0.0002))[["gnis_name", "streamorde", "qe_ma", "geometry"]]
        folium.GeoJson(
            s2, name="Streams",
            style_function=lambda f: {"color": "#3b82c4", "weight": 0.6 + 0.4 * f["properties"]["streamorde"], "opacity": 0.6},
            tooltip=folium.GeoJsonTooltip(["gnis_name", "qe_ma"], aliases=["Stream", "Mean flow (cfs)"]),
        ).add_to(m)

    vmax = max(float(kw_range[1]), 1.0)
    cmap = cm.LinearColormap(["#fde68a", "#f59e0b", "#dc2626", "#7f1d1d"],
                             vmin=float(kw_range[0]), vmax=vmax, caption="Site capacity (kW)")

    if show_parcels and len(parc):
        pg = parc.merge(parcel_roll[["parcel_idx", "kw_on_parcel_alone", "streams", "sites"]], on="parcel_idx",
                        suffixes=("", "_all")).drop_duplicates("parcel_idx")
        pg = pg[["LOCALITY", "PARCELID"] + OWN + ["acres", "streams", "sites", "kw_on_parcel_alone", "head_m", "geometry"]]
        folium.GeoJson(
            pg, name="Parcels crossed",
            style_function=lambda f: {
                "color": "#6b21a8", "weight": 1.2,
                "fillColor": "#a855f7",
                "fillOpacity": 0.35 if f["properties"]["kw_on_parcel_alone"] >= kw_range[0] else 0.12,
            },
            tooltip=folium.GeoJsonTooltip(
                ["LOCALITY", "PARCELID"] + OWN + ["acres", "streams", "sites", "kw_on_parcel_alone"],
                aliases=["County", "Parcel ID"] + (["Owner"] if HAS_OWNERS else [])
                + ["Acres", "Stream(s)", "Site #", "kW achievable on this parcel alone"],
            ),
        ).add_to(m)

    fg = folium.FeatureGroup(name="Hydro sites")
    for r in sites.itertuples():
        tip = (f"<b>Site {r.site_id}: {r.stream}</b><br>{r.kw:.0f} kW · {r.annual_mwh:,.0f} MWh/yr "
               f"(CF {r.capacity_factor:.0%})<br>Head {r.gross_head_m:.0f} m ({r.gross_head_ft:.0f} ft) over "
               f"{r.penstock_m:.0f} m<br>Design flow {r.design_flow_cfs} cfs of {r.stream_mean_flow_cfs} cfs mean "
               f"(driest month {r.driest_month_flow_cfs} cfs)")
        coords = [(y, x) for x, y in r.geometry.coords]
        folium.PolyLine(coords, color=cmap(min(r.kw, vmax)), weight=6, opacity=0.95, tooltip=tip).add_to(fg)
        folium.CircleMarker(coords[0], radius=5, color="#111", fill=True, fill_color="#22c55e", fill_opacity=1,
                            tooltip=f"Site {r.site_id} intake").add_to(fg)
        folium.CircleMarker(coords[-1], radius=5, color="#111", fill=True, fill_color="#1d4ed8", fill_opacity=1,
                            tooltip=f"Site {r.site_id} powerhouse").add_to(fg)
    fg.add_to(m)
    cmap.add_to(m)
    folium.LayerControl(collapsed=True).add_to(m)

    st_folium(m, use_container_width=True, height=720, returned_objects=[])
    st.caption("Green dot = intake, blue dot = powerhouse. Darker purple parcels can host the minimum capacity "
               "entirely within their own boundaries.")

with tab_sites:
    if len(sites):
        cols = ["site_id", "stream", "kw", "annual_mwh", "capacity_factor", "gross_head_m", "gross_head_ft",
                "penstock_m", "design_flow_cfs", "stream_mean_flow_cfs", "driest_month_flow_cfs",
                "stream_order", "intake_elev_m"]
        tbl = sites[cols].copy()
        c = sites.geometry
        tbl["intake_lat"] = [g.coords[0][1] for g in c]
        tbl["intake_lon"] = [g.coords[0][0] for g in c]
        st.dataframe(tbl, hide_index=True, width="stretch",
                     column_config={"capacity_factor": st.column_config.NumberColumn(format="percent")})
        d1, d2 = st.columns(2)
        d1.download_button("Download sites (CSV)", tbl.to_csv(index=False), "microhydro_sites.csv", "text/csv")
        d2.download_button("Download sites (GeoJSON)", sites[cols + ["geometry"]].to_json(),
                           "microhydro_sites.geojson", "application/geo+json")
    else:
        st.info("No sites match these settings — try a longer penstock, a lower minimum kW, or a higher diversion share.")

with tab_parcels:
    if len(parcel_roll):
        st.markdown(
            "Every tax parcel the intake→powerhouse run crosses. **kW on parcel alone** is what the share of head "
            "falling inside that one parcel could produce at the site's design flow — i.e. what a single owner could "
            "build without a neighbor's easement.")
        show = parcel_roll.drop(columns=["parcel_idx"])
        st.dataframe(show, hide_index=True, width="stretch")
        g = parc.merge(parcel_roll[["parcel_idx", "kw_on_parcel_alone", "sites", "streams"]], on="parcel_idx",
                       suffixes=("", "_all")).drop_duplicates("parcel_idx")
        d1, d2 = st.columns(2)
        d1.download_button("Download parcels (CSV)", show.to_csv(index=False), "microhydro_parcels.csv", "text/csv")
        d2.download_button("Download parcels (GeoJSON)",
                           g[["LOCALITY", "PARCELID"] + OWN + ["acres", "streams", "sites", "kw_on_parcel_alone", "geometry"]].to_json(),
                           "microhydro_parcels.geojson", "application/geo+json")
        st.caption(("Owner names are loaded from your local owners file (not part of the shared app). "
                    if HAS_OWNERS else
                    "Owner names aren't included in the shared app — look up a Parcel ID in the Albemarle County "
                    "GIS-Web viewer or Nelson County's online parcel viewer. ")
                   + "Very large parcels (thousands of acres) along the Blue Ridge are usually George Washington "
                   "National Forest or Shenandoah National Park.")
    else:
        st.info("No parcels — no sites match the current settings.")

with tab_method:
    st.markdown(f"""
**Power.** P = 9.81 × η × Q × H<sub>net</sub>, with Q in m³/s and H in metres. 100 kW at η = {eff:.2f} needs
Q × H<sub>net</sub> ≈ {100 / (9.81 * eff):.1f} m⁴/s — e.g. ~{100 / (9.81 * eff * 50) / 0.0283168:.0f} cfs through 50 m of head,
or ~{100 / (9.81 * eff * 15) / 0.0283168:.0f} cfs through 15 m.

**Flow.** NHDPlus V2 EROM modeled mean-annual and monthly flows for every stream reach, scaled down within a reach by
drainage area so an intake near the top of a reach isn't credited with water that joins lower down. Design flow =
diversion share × (mean annual or driest-month flow). Annual energy runs each month at the lesser of design flow and
the diversion share of that month's flow.

**Head.** NHDPlus smoothed reach elevations (derived from the 30 m National Elevation Dataset), interpolated linearly
along each reach in 250 m pieces. The pipeline is assumed to follow the stream; a real penstock can often cut a
straighter, shorter path, so these heads are typically conservative for a given pipe length.

**Parcels.** VGIN Virginia statewide parcels (Albemarle and Nelson County data), intersected with each site's run.

**Caveats — this is a desk screen.**
- Modeled flows can be off by ±30% or more on small streams; confirm with a season of gauging (or the nearest USGS
  gauge, e.g. Tye River near Lovingston) before any design.
- 30 m elevation smooths out falls and cascades; a lidar survey (Virginia has statewide 3DEP lidar) will refine head.
- Much of the steepest water is on National Forest / National Park land or in VDWR-designated trout streams.
  Expect FERC (or a FERC exemption), VDEQ/USACE water and wetland permits, and VDWR review for any site.
- Interconnection at 100 kW needs a Dominion / Central Virginia Electric Co-op interconnection agreement.
""", unsafe_allow_html=True)
