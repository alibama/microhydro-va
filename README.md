# Micro-hydro screening — Albemarle & Nelson Counties, VA

A Streamlit map of stream stretches, and the tax parcels they cross, that have enough flow and drop for a
~100 kW run-of-river micro-hydro plant.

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

To refresh the data from the source services (takes about 3 minutes):

```bash
python build_data.py --force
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
- `app.py` is the Streamlit UI. Sliders set the size range, penstock length, design-flow basis, diversion share,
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

- **Flow:** USGS NHDPlus V2 EROM modeled flow. On small streams it can be off by ±30% or more, so gauge a site
  before designing.
- **Head:** smoothed elevations from 30 m terrain data. Lidar or a field survey will refine them.
- **Parcels:** VGIN Virginia statewide parcels. Parcel lines are for cartographic use, not legal boundaries.
- **Public land:** much of the steepest water is on George Washington National Forest or Shenandoah National Park
  land.
- **Permits:** any real project needs FERC, VDEQ, USACE and VDWR review, plus a utility interconnection agreement.

## License

MIT for the code. The data comes from the public sources listed above.
