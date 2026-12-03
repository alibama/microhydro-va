"""Download and cache the source data for the micro-hydro screening app.

Sources (all public, no keys):
  * County boundaries  - US Census TIGERweb
  * Streams + flow     - USGS NHDPlus V2 flowline network (EROM modeled monthly
                         & mean-annual flow, smoothed reach elevations from NED)
  * Tax parcels        - VGIN Virginia statewide parcels (VDEM)

Run once (takes a few minutes):  python build_data.py
Outputs go to ./data/*.parquet
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests

DATA = Path(__file__).parent / "data"
COUNTIES = {"51003": "Albemarle", "51125": "Nelson"}

TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/State_County/MapServer/1/query"
NHD_WFS = "https://api.water.usgs.gov/geoserver/wmadata/ows"
PARCELS = "https://vginmaps.vdem.virginia.gov/arcgis/rest/services/VA_Base_Layers/VA_Parcels/FeatureServer/0/query"

S = requests.Session()
S.headers["User-Agent"] = "microhydro-screening/0.1"

FLOW_COLS = [
    "comid", "gnis_name", "lengthkm", "ftype", "streamorde", "hydroseq", "dnhydroseq",
    "divergence", "areasqkm", "totdasqkm", "maxelevsmo", "minelevsmo", "slope", "qe_ma",
] + [f"qe_{m:02d}" for m in range(1, 13)]


def arcgis_geojson(url: str, params: dict) -> dict:
    r = S.post(url, data={**params, "f": "geojson"}, timeout=180)
    r.raise_for_status()
    return r.json()


def fetch_counties() -> gpd.GeoDataFrame:
    where = "GEOID IN ({})".format(",".join(f"'{g}'" for g in COUNTIES))
    gj = arcgis_geojson(TIGER, {"where": where, "outFields": "NAME,GEOID", "outSR": 4326})
    return gpd.GeoDataFrame.from_features(gj["features"], crs=4326)


def fetch_flowlines(counties: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    # Pad the bbox so reaches that run downstream out of the counties still chain.
    minx, miny, maxx, maxy = counties.total_bounds
    pad = 0.05
    bbox = f"{minx - pad},{miny - pad},{maxx + pad},{maxy + pad},EPSG:4326"
    frames, start, page = [], 0, 2000
    while True:
        r = S.get(NHD_WFS, params={
            "service": "WFS", "version": "1.1.0", "request": "GetFeature",
            "typeName": "wmadata:nhdflowline_network", "outputFormat": "application/json",
            "bbox": bbox, "maxFeatures": page, "startIndex": start, "sortBy": "comid",
        }, timeout=300)
        r.raise_for_status()
        feats = r.json()["features"]
        if not feats:
            break
        frames.append(gpd.GeoDataFrame.from_features(feats, crs=4326))
        print(f"  flowlines: {start + len(feats)}", flush=True)
        if len(feats) < page:
            break
        start += page
    gdf = pd.concat(frames, ignore_index=True)
    gdf = gdf.drop_duplicates("comid")
    gdf = gdf[[c for c in FLOW_COLS if c in gdf.columns] + ["geometry"]]
    # Drop 2D/3D noise: force 2D lines
    gdf["geometry"] = gdf.geometry.force_2d()
    return gpd.GeoDataFrame(gdf, crs=4326)


def fetch_parcels() -> gpd.GeoDataFrame:
    where = "FIPS IN ({})".format(",".join(f"'{g}'" for g in COUNTIES))
    ids = S.get(PARCELS, params={"where": where, "returnIdsOnly": "true", "f": "json"}, timeout=120).json()["objectIds"]
    ids.sort()
    frames = []
    chunk = 1000
    for i in range(0, len(ids), chunk):
        sel = ids[i:i + chunk]
        gj = arcgis_geojson(PARCELS, {
            "objectIds": ",".join(map(str, sel)),
            "outFields": "FIPS,LOCALITY,PARCELID,PTM_ID,Shape__Area",
            "outSR": 4326, "geometryPrecision": 6,
        })
        frames.append(gpd.GeoDataFrame.from_features(gj["features"], crs=4326))
        print(f"  parcels: {min(i + chunk, len(ids))}/{len(ids)}", flush=True)
    gdf = pd.concat(frames, ignore_index=True)
    return gpd.GeoDataFrame(gdf, crs=4326)


def main() -> None:
    DATA.mkdir(exist_ok=True)
    force = "--force" in sys.argv

    out = DATA / "counties.parquet"
    if force or not out.exists():
        print("Counties…")
        fetch_counties().to_parquet(out)

    counties = gpd.read_parquet(out)

    out = DATA / "flowlines.parquet"
    if force or not out.exists():
        print("NHDPlus flowlines…")
        fetch_flowlines(counties).to_parquet(out)

    out = DATA / "parcels.parquet"
    if force or not out.exists():
        print("Parcels (VGIN)…")
        parcels = fetch_parcels()
        # Keep only parcels within 30 m of a mapped stream -- the only ones a
        # site can cross. Cuts ~65k parcels to ~10k (small enough to commit
        # and to fit in Streamlit Community Cloud's memory).
        flow = gpd.read_parquet(DATA / "flowlines.parquet").to_crs(32617)
        near = flow[flow["qe_ma"] > 0].buffer(30)
        hit = parcels.to_crs(32617).sindex.query(near, predicate="intersects")[1]
        parcels = parcels.iloc[sorted(set(hit))].reset_index(drop=True)
        print(f"  kept {len(parcels)} streamside parcels")
        parcels.to_parquet(out)

    print("Done:", ", ".join(p.name for p in DATA.glob("*.parquet")))


if __name__ == "__main__":
    main()
