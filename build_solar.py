"""Build ground-mount solar suitability data for the solar page.

    pip install rasterio      # build step only
    python build_solar.py

For every 1-arc-second (~30 m) cell over both counties:
  * slope and aspect from USGS 3DEP 1" DEM
  * open land (grass, crop, shrub, bare) from ESA WorldCover 2021 (10 m, mode-resampled)
and classifies it:
  1 open, flat (<3 % slope, any aspect)      2 open, 3-8 % facing S      3 open, 3-8 % facing E/W
  4 open, 8-15 % facing S                    5 open, 8-15 % facing E/W   0 otherwise (forest, built,
                                                                           water, north slopes, >15 %)
Then sums acres of each class inside every tax parcel and measures distance to
the nearest transmission line (HIFLD) and substation (OpenStreetMap).

Outputs (committed):
  data/solar_parcels.parquet  per-parcel acres by class, grid distances, outlines (parcels with >=2 open acres)
  data/solar_overlay.npz      class grid at ~90 m for the map
  data/grid_lines.parquet     transmission lines     data/substations.parquet  substations
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import requests

from build_data import COUNTIES, fetch_parcels

DATA = Path(__file__).parent / "data"
BBOX = (-79.30, 37.50, -78.15, 38.35)
RES = 1 / 3600
DEM = "/vsicurl/https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1/TIFF/current/{t}/USGS_1_{t}.tif"
DEM_TILES = ["n38w079", "n38w080", "n39w079", "n39w080"]
WORLDCOVER = "/vsicurl/https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_N36W081_Map.tif"
HIFLD = ("https://services2.arcgis.com/FiaPA4ga0iQKduv3/arcgis/rest/services/"
         "US_Electric_Power_Transmission_Lines/FeatureServer/0/query")
OVERPASS = "https://overpass-api.de/api/interpreter"
CLASSES = ["flat", "s_3_8", "ew_3_8", "s_8_15", "ew_8_15"]


def grid():
    from rasterio.transform import from_origin
    w, s, e, n = BBOX
    nx, ny = int(round((e - w) / RES)), int(round((n - s) / RES))
    return from_origin(w, n, RES, RES), ny, nx


def read_dem(transform, ny, nx):
    import rasterio
    from rasterio.warp import Resampling, reproject
    out = np.full((ny, nx), np.nan, dtype="float32")
    for t in DEM_TILES:
        with rasterio.open(DEM.format(t=t)) as src:
            tmp = np.full((ny, nx), np.nan, dtype="float32")
            reproject(rasterio.band(src, 1), tmp, dst_transform=transform, dst_crs="EPSG:4326",
                      dst_nodata=np.nan, resampling=Resampling.bilinear)
            out = np.where(np.isnan(out), tmp, out)
        print(f"  DEM {t}", flush=True)
    return out


def read_landcover(transform, ny, nx):
    import rasterio
    from rasterio.warp import Resampling, reproject
    out = np.zeros((ny, nx), dtype="uint8")
    with rasterio.open(WORLDCOVER) as src:
        reproject(rasterio.band(src, 1), out, dst_transform=transform, dst_crs="EPSG:4326",
                  resampling=Resampling.mode)
    return out


def classify(dem, lc):
    lat = BBOX[3] - (np.arange(dem.shape[0]) + 0.5) * RES
    dx = RES * 111_320 * np.cos(np.radians(lat))[:, None]
    dy = RES * 110_950
    gy, gx = np.gradient(dem)
    dzdx = gx / dx            # + = rising to the east
    dzdy = -gy / dy           # rows run north->south; + = rising to the north
    slope = np.hypot(dzdx, dzdy) * 100
    # aspect = compass direction the slope faces (downhill), 0 = N, 180 = S
    aspect = (np.degrees(np.arctan2(-dzdx, -dzdy)) + 360) % 360
    south = (aspect >= 112.5) & (aspect <= 247.5)
    ew = ((aspect >= 67.5) & (aspect < 112.5)) | ((aspect > 247.5) & (aspect <= 292.5))
    open_ = np.isin(lc, [20, 30, 40, 60])
    c = np.zeros(dem.shape, dtype="uint8")
    c[open_ & (slope < 3)] = 1
    c[open_ & (slope >= 3) & (slope < 8) & south] = 2
    c[open_ & (slope >= 3) & (slope < 8) & ew] = 3
    c[open_ & (slope >= 8) & (slope < 15) & south] = 4
    c[open_ & (slope >= 8) & (slope < 15) & ew] = 5
    c[np.isnan(dem)] = 0
    cell_acres = (dx * dy / 4046.86).astype("float32")  # per row
    return c, np.broadcast_to(cell_acres, dem.shape)


def overlay(c, block=3):
    ny, nx = (c.shape[0] // block) * block, (c.shape[1] // block) * block
    b = c[:ny, :nx].reshape(ny // block, block, nx // block, block).transpose(0, 2, 1, 3).reshape(ny // block, nx // block, -1)
    # display class: 1 = flat/gentle south, 2 = steeper south, 3 = east/west; 0 if < half the block is usable
    disp = np.select([np.isin(b, [1, 2]), b == 4, np.isin(b, [3, 5])], [1, 2, 3], 0)
    counts = np.stack([(disp == k).sum(-1) for k in (1, 2, 3)], -1)
    out = np.where(counts.sum(-1) >= (block * block) / 2, counts.argmax(-1) + 1, 0).astype("uint8")
    return out


def fetch_lines() -> gpd.GeoDataFrame:
    r = requests.post(HIFLD, data={
        "where": "1=1", "geometry": ",".join(map(str, BBOX)), "geometryType": "esriGeometryEnvelope",
        "inSR": 4326, "outSR": 4326, "outFields": "VOLTAGE,VOLT_CLASS,OWNER", "f": "geojson"}, timeout=180)
    g = gpd.GeoDataFrame.from_features(r.json()["features"], crs=4326)
    g["kv"] = g["VOLTAGE"].where(g["VOLTAGE"] > 0)
    return g[["kv", "VOLT_CLASS", "OWNER", "geometry"]]


def fetch_substations() -> gpd.GeoDataFrame:
    w, s, e, n = BBOX
    q = f'[out:json][timeout:120];nwr["power"="substation"]({s},{w},{n},{e});out tags center;'
    for attempt in range(6):
        r = requests.post(OVERPASS, data={"data": q}, timeout=200,
                          headers={"User-Agent": "renewable-screening/0.1"})
        if r.ok and r.headers.get("content-type", "").startswith("application/json"):
            break
        wait = 15 * 2 ** attempt
        print(f"  Overpass busy ({r.status_code}); retrying in {wait}s", flush=True)
        time.sleep(wait)
    else:
        raise SystemExit("Overpass unavailable — try again later")
    rows = []
    for el in r.json()["elements"]:
        lat = el.get("lat") or el.get("center", {}).get("lat")
        lon = el.get("lon") or el.get("center", {}).get("lon")
        t = el.get("tags", {})
        rows.append({"name": t.get("name", ""), "kind": t.get("substation", ""), "operator": t.get("operator", ""),
                     "voltage": t.get("voltage", ""), "lat": lat, "lon": lon})
    df = pd.DataFrame(rows).dropna(subset=["lat"])
    return gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df.lon, df.lat), crs=4326)


def main() -> None:
    import rasterio.features

    force = "--force" in sys.argv
    if force or not (DATA / "grid_lines.parquet").exists():
        print("Transmission lines (HIFLD)…")
        fetch_lines().to_parquet(DATA / "grid_lines.parquet")
    if force or not (DATA / "substations.parquet").exists():
        print("Substations (OpenStreetMap)…")
        fetch_substations().to_parquet(DATA / "substations.parquet")

    transform, ny, nx = grid()
    print(f"Grid {ny} x {nx}")
    print("Elevation (3DEP)…")
    dem = read_dem(transform, ny, nx)
    print("Land cover (WorldCover)…")
    lc = read_landcover(transform, ny, nx)
    cls, cell_acres = classify(dem, lc)
    for k, name in enumerate(["none"] + CLASSES):
        print(f"  {name}: {cell_acres[cls == k].sum():,.0f} acres")
    np.savez_compressed(DATA / "solar_overlay.npz", cls=overlay(cls), bounds=np.array(BBOX))

    cache = DATA / "_parcels_all.parquet"  # gitignored local cache
    if force or not cache.exists():
        print("All parcels (VGIN)…")
        p = fetch_parcels()
        p[p["FIPS"].isin(COUNTIES)].reset_index(drop=True).to_parquet(cache)
    parcels = gpd.read_parquet(cache)

    print("Zonal sums…")
    pid = rasterio.features.rasterize(
        ((g, i + 1) for i, g in enumerate(parcels.geometry) if g is not None),
        out_shape=(ny, nx), transform=transform, fill=0, dtype="int32")
    n = len(parcels) + 1
    out = pd.DataFrame(index=range(len(parcels)))
    for k, name in enumerate(CLASSES, start=1):
        m = cls == k
        out[name] = np.bincount(pid[m], weights=cell_acres[m], minlength=n)[1:].round(2)
    m = lc == 10
    out["forest"] = np.bincount(pid[m], weights=cell_acres[m], minlength=n)[1:].round(1)

    res = parcels[["FIPS", "LOCALITY", "PARCELID"]].copy()
    res = pd.concat([res, out], axis=1)
    utm = parcels.to_crs(32617)
    res["acres"] = (utm.area / 4046.86).round(1).values

    pts = utm.geometry.representative_point()
    lines = gpd.read_parquet(DATA / "grid_lines.parquet").to_crs(32617)
    subs = gpd.read_parquet(DATA / "substations.parquet").to_crs(32617)
    j = gpd.sjoin_nearest(gpd.GeoDataFrame(geometry=pts), lines[["kv", "geometry"]], distance_col="d")
    j = j[~j.index.duplicated()]
    res["km_line"] = (j["d"] / 1000).round(2).values
    res["line_kv"] = j["kv"].values
    j = gpd.sjoin_nearest(gpd.GeoDataFrame(geometry=pts), subs[["name", "kind", "geometry"]], distance_col="d")
    j = j[~j.index.duplicated()]
    res["km_sub"] = (j["d"] / 1000).round(2).values
    res["sub_name"] = j["name"].fillna("").values
    res["sub_kind"] = j["kind"].fillna("").values

    fed = gpd.read_parquet(DATA / "federal_land.parquet").to_crs(32617).union_all()
    import shapely
    res["federal"] = shapely.contains_xy(fed, pts.x.values, pts.y.values)

    keep = res[CLASSES].sum(axis=1) >= 2.0
    geom = utm.geometry.where(keep, None).simplify(5)
    res = gpd.GeoDataFrame(res[keep.values].reset_index(drop=True),
                           geometry=gpd.GeoSeries(geom[keep].values, crs=32617).to_crs(4326).values, crs=4326)
    res.to_parquet(DATA / "solar_parcels.parquet")
    print(f"Done: {len(res)} parcels with >= 2 open acres")


if __name__ == "__main__":
    main()
