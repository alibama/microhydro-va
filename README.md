# Renewable screening — Albemarle & Nelson Counties, VA

Live at **https://hydrova.streamlit.app/**. A Streamlit app with three pages:

- **Micro-hydro:** stream stretches, and the tax parcels they cross, with enough flow and drop for a ~100 kW
  run-of-river plant.
- **Ground-mount solar:** open, buildable land (no tree clearing, ≤15% slope, not north-facing) summed for every
  parcel, with the distance to the nearest transmission line and substation.
- **Small wind:** hub-height wind and turbine output for every ~250 m cell, plus the parcels whose windiest spot
  clears a chosen capacity factor. Turbine size and tower height are adjustable.
- **Other options & quarry water:** a ranked list of alternatives for the area, and a calculator for using a flooded
  quarry for heat-pump heating and cooling, storage, floating solar or fire water.

It's a **desk screen** built on modeled flows and 30 m elevation. Use it to pick places worth a site visit,
not to design a plant.

## Run it

```bash
pip install -r requirements.txt
streamlit run app.py
```

The repo already includes the processed data in `data/`, so it runs as-is, including on
[Streamlit Community Cloud](https://streamlit.io/cloud). To deploy there, choose **New app**, point it at this
repo, and set the main file to `app.py`.

To refresh the data from the source services:

```bash
python build_data.py --force                          # streams + parcels, ~3 min
pip install rasterio && python build_wind.py --force  # wind atlas, federal land, parcel wind, ~3 min
python build_solar.py --force                         # DEM, land cover, grid lines, parcel solar acres, ~5 min
```

## How it works

- `build_data.py` downloads three things:
  - Census TIGER county lines
  - USGS NHDPlus V2 stream reaches, with modeled monthly flow and smoothed elevation
  - VGIN statewide tax parcels for FIPS 51003 (Albemarle) and 51125 (Nelson), keeping only parcels within 30 m of
    a stream
- `hydro.py` does the screening:
  - It cuts streams into 250 m pieces and tests each piece as an intake, with a pipeline running downstream up to
    the maximum penstock length.
  - It computes power as P = 9.81·η·Q·H and estimates annual energy from monthly flows.
  - It removes overlapping candidates so each stretch of stream belongs to one site.
  - For each site, it splits the run across the parcels it crosses. This shows the head, and the kW, that one
    landowner could develop on their own parcel.
- `build_wind.py` reads Global Wind Atlas v4 Weibull A and k at 50 and 100 m over the two counties, with no full
  download. It also fetches USFS and NPS land and records each parcel's windiest cell. `wind.py` scales wind to hub
  height and integrates a generic turbine curve.
- `build_solar.py` uses the USGS 3DEP 30 m DEM (slope and aspect) and ESA WorldCover 2021 (open land) to classify
  every ~30 m cell, sums acres per parcel, and measures distances to HIFLD transmission lines and OpenStreetMap
  substations.
- `app.py` routes to `page_hydro.py`, `page_wind.py` and `page_other.py`. The hydro page is the Streamlit UI. Sliders set the size range, penstock length, design-flow basis, diversion share,
  efficiency and friction loss. Sites and parcels can be downloaded as CSV or GeoJSON.

## Owner names (optional, local only)

The shared app shows parcel IDs only. To see owner names on your own machine:

```bash
python fetch_owners.py
```

- This writes `data/owners.parquet`, which is **gitignored**, so it is never pushed or deployed. The app adds an
  Owner column whenever that file exists.
- **Albemarle:** owner names come from the county's public ArcGIS parcel layer.
- **Nelson:** the county's GIS viewer prohibits bulk extraction of owner records, so the script doesn't scrape it.
  Request the real-estate owner file from the Nelson County Commissioner of the Revenue, then load it:

```bash
python fetch_owners.py --skip-albemarle --nelson-csv nelson_owners.csv --id-col TAXMAP --owner-col OWNER
```

## Data sources and caveats

- **Wind:** Global Wind Atlas v4 (DTU / World Bank, CC BY 4.0), ~250 m grid. It can't resolve individual knobs
  or tree lines, so measure on site before buying a turbine.
- **Solar:** USGS 3DEP; ESA WorldCover 2021 (CC BY 4.0); HIFLD transmission lines; substations © OpenStreetMap
  contributors (ODbL). Floodplains, wetlands and utility hosting capacity are not screened.
- **Federal land:** USFS Basic Ownership and NPS boundaries.
- **Flow:** USGS NHDPlus V2 EROM modeled flow. On small streams it can be off by ±30% or more, so gauge a site
  before designing.
- **Head:** smoothed elevations from 30 m terrain data. Lidar or a field survey will refine them.
- **Parcels:** VGIN Virginia statewide parcels. Parcel lines are for cartographic use, not legal boundaries.
- **Public land:** much of the steepest water is on George Washington National Forest or Shenandoah National Park
  land.
- **Permits:** any real project needs FERC, VDEQ, USACE and VDWR review, plus a utility interconnection agreement.

## License

MIT for the code. The data comes from the public sources listed above.
