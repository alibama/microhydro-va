"""Download and cache wind resource + federal land data for the wind page.

    pip install rasterio      # only needed for this build step, not for the app
    python build_wind.py

Outputs (all small enough to commit):
  data/wind.npz               Global Wind Atlas v4 Weibull A & k at 10/50/100 m, ~250 m grid
  data/wind_parcels.parquet   every parcel's best wind cell (+ simplified outline for windy ones)
  data/federal_land.parquet   USFS-owned land and NPS units (Shenandoah NP, Blue Ridge Parkway)
"""
from __future__ import annotations

import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import requests

from build_data import COUNTIES, fetch_parcels

DATA = Path(__file__).parent / "data"
BBOX = (-79.30, 37.50, -78.15, 38.35)  # lon/lat, both counties + margin
GWA = "/vsicurl/https://gwa.cdn.nazkamapps.com/country_tifs_v4/USA_{layer}_{h}m.tif"
HEIGHTS = (10, 50, 100)

USFS = "https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_BasicOwnership_01/MapServer/0/query"
NPS = ("https://services1.arcgis.com/fBc8EJBxQRMcHlei/arcgis/rest/services/"
       "NPS_Land_Resources_Division_Boundary_and_Tract_Data_Service/FeatureServer/2/query")


def fetch_wind() -> None:
    import rasterio
    from rasterio.windows import from_bounds

    out, transform = {}, None
    for h in HEIGHTS:
        for layer, key in (("combined-Weibull-A", "A"), ("combined-Weibull-k", "k")):
            with rasterio.open(GWA.format(layer=layer, h=h)) as src:
                win = from_bounds(*BBOX, src.transform)
                out[f"{key}{h}"] = src.read(1, window=win).astype("float32")
                transform = src.window_transform(win)
            print(f"  {layer} {h} m: {out[f'{key}{h}'].shape}", flush=True)
    np.savez_compressed(DATA / "wind.npz", transform=np.array(transform)[:6], **out)


def fetch_federal(counties: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    params = {
        "where": "1=1", "geometry": ",".join(map(str, BBOX)), "geometryType": "esriGeometryEnvelope",
        "inSR": 4326, "spatialRel": "esriSpatialRelIntersects", "outSR": 4326, "f": "geojson",
    }
    frames = []
    for url, fields, label in ((USFS, "*", "National Forest"), (NPS, "UNIT_NAME", None)):
        gj = requests.post(url, data={**params, "outFields": fields}, timeout=180).json()
        g = gpd.GeoDataFrame.from_features(gj["features"], crs=4326)
        g["name"] = label or g["UNIT_NAME"]
        frames.append(g[["name", "geometry"]])
    fed = pd.concat(frames, ignore_index=True)
    fed = gpd.GeoDataFrame(fed, crs=4326).dissolve("name", as_index=False)
    fed = gpd.clip(fed, counties.union_all().buffer(0.01))
    fed["geometry"] = fed.to_crs(32617).simplify(30).to_crs(4326)
    return fed


def parcel_wind(parcels: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """For each parcel, the grid cell with the highest 50 m mean wind (by Weibull A)."""
    w = np.load(DATA / "wind.npz")
    a, b, c, d, e, f = w["transform"]
    A50 = np.nan_to_num(w["A50"], nan=0)
    ny, nx = A50.shape
    # sample every cell centre that falls in each parcel; tiny parcels get their centroid cell
    xs = c + a * (np.arange(nx) + 0.5)
    ys = f + e * (np.arange(ny) + 0.5)
    X, Y = np.meshgrid(xs, ys)
    pts = gpd.GeoDataFrame({"cell": np.arange(nx * ny)}, geometry=gpd.points_from_xy(X.ravel(), Y.ravel()), crs=4326)
    j = gpd.sjoin(pts, parcels[["geometry"]], predicate="within")
    best = (j.assign(A=A50.ravel()[j["cell"]]).sort_values("A", ascending=False)
            .drop_duplicates("index_right").set_index("index_right")["cell"])
    cent = parcels.geometry.representative_point()
    col = np.clip(((cent.x - c) / a).astype(int), 0, nx - 1)
    row = np.clip(((cent.y - f) / e).astype(int), 0, ny - 1)
    cell = pd.Series(row * nx + col, index=parcels.index)
    cell.update(best)
    out = parcels[["FIPS", "LOCALITY", "PARCELID"]].copy()
    out["cell"] = cell.astype(int).values
    out["acres"] = (parcels.to_crs(32617).area / 4046.86).round(1).values
    out["A50_best"] = A50.ravel()[out["cell"]]
    # Keep outlines only where it could plausibly be windy enough (keeps the file small)
    windy = out["A50_best"] >= 5.0
    geom = parcels.geometry.where(windy, None)
    geom = gpd.GeoSeries(geom, crs=4326).to_crs(32617).simplify(5).to_crs(4326)
    return gpd.GeoDataFrame(out, geometry=geom.values, crs=4326)


def main() -> None:
    force = "--force" in sys.argv
    counties = gpd.read_parquet(DATA / "counties.parquet")
    if force or not (DATA / "wind.npz").exists():
        print("Global Wind Atlas…")
        fetch_wind()
    if force or not (DATA / "federal_land.parquet").exists():
        print("Federal land…")
        fetch_federal(counties).to_parquet(DATA / "federal_land.parquet")
    if force or not (DATA / "wind_parcels.parquet").exists():
        print("All parcels (VGIN) for wind zonal stats…")
        parcels = fetch_parcels()
        parcels = parcels[parcels["FIPS"].isin(COUNTIES)].reset_index(drop=True)
        pw = parcel_wind(parcels)
        print(f"  {len(pw)} parcels, {pw.geometry.notna().sum()} with outlines")
        pw.to_parquet(DATA / "wind_parcels.parquet")
    print("Done.")


if __name__ == "__main__":
    main()
