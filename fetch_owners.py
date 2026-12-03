"""Build a LOCAL-ONLY owner-name table: data/owners.parquet (gitignored).

    python fetch_owners.py                         # Albemarle, from the county's public parcel layer
    python fetch_owners.py --nelson-csv FILE.csv   # also load a Nelson owner file you obtained

Albemarle County publishes parcel owners in its public ArcGIS Online layer
("Parcels", item aa56c3e06a344f1c8a40b109dfbb4076; licence: view/download/use
for lawful purposes). Its `gpin` field matches the VGIN statewide PARCELID.

Nelson County's GIS viewer (nelsoncountygis.org) forbids bulk extraction of
owner records, so this script does NOT scrape it. To include Nelson owners,
request the real-estate owner file from the Nelson County Commissioner of the
Revenue (Virginia FOIA) or buy one, then pass it with --nelson-csv. The CSV needs
a parcel/tax-map column matching VGIN PARCELIDs like "86 A 21" (spacing is
ignored) and an owner column; use --id-col / --owner-col if the names differ.

The app shows an Owner column automatically whenever data/owners.parquet exists.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
import requests

DATA = Path(__file__).parent / "data"
ALB = "https://services2.arcgis.com/khVz7mitcPJHUnlM/arcgis/rest/services/redacted_parcels/FeatureServer/0/query"


def albemarle() -> pd.DataFrame:
    s = requests.Session()
    s.headers["User-Agent"] = "microhydro-screening/0.1"
    rows, offset = [], 0
    while True:
        r = s.get(ALB, params={
            "where": "1=1", "outFields": "gpin,owner,owner2", "returnGeometry": "false",
            "orderByFields": "u_id", "resultOffset": offset, "resultRecordCount": 2000, "f": "json",
        }, timeout=120)
        r.raise_for_status()
        feats = r.json().get("features", [])
        if not feats:
            break
        rows += [f["attributes"] for f in feats]
        offset += len(feats)
        print(f"  Albemarle owners: {offset}", flush=True)
    df = pd.DataFrame(rows).dropna(subset=["gpin"])
    df["owner"] = df["owner"].fillna("").str.strip()
    o2 = df["owner2"].fillna("").str.strip()
    df.loc[o2 != "", "owner"] = df["owner"] + "; " + o2
    # One GPIN can carry several tax-map records (condos, leaseholds): join distinct owners.
    df = (df.groupby("gpin")["owner"]
          .agg(lambda s: " | ".join(dict.fromkeys(x for x in s if x)))
          .reset_index())
    return pd.DataFrame({"FIPS": "51003", "PARCELID": df["gpin"].astype(str), "OWNER": df["owner"]})


def nelson(path: str, id_col: str, owner_col: str) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
    missing = [c for c in (id_col, owner_col) if c not in df.columns]
    if missing:
        raise SystemExit(f"{path}: missing column(s) {missing}; columns are {list(df.columns)}")
    return pd.DataFrame({"FIPS": "51125", "PARCELID": df[id_col], "OWNER": df[owner_col].fillna("").str.strip()})


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--nelson-csv")
    ap.add_argument("--id-col", default="PARCELID")
    ap.add_argument("--owner-col", default="OWNER")
    ap.add_argument("--skip-albemarle", action="store_true")
    a = ap.parse_args()

    out = DATA / "owners.parquet"
    frames = []
    if out.exists():
        prev = pd.read_parquet(out)
        keep = set()
        if a.skip_albemarle:
            keep.add("51003")
        if not a.nelson_csv:
            keep.add("51125")
        frames.append(prev[prev["FIPS"].isin(keep)])
    if not a.skip_albemarle:
        print("Albemarle County owners…")
        frames.append(albemarle())
    if a.nelson_csv:
        print("Nelson County owners from", a.nelson_csv)
        frames.append(nelson(a.nelson_csv, a.id_col, a.owner_col))

    df = pd.concat(frames, ignore_index=True)
    DATA.mkdir(exist_ok=True)
    df.to_parquet(out, index=False)

    # match rate against the cached parcels
    p = DATA / "parcels.parquet"
    if p.exists():
        norm = lambda s: s.fillna("").astype(str).str.upper().str.split().str.join(" ")
        parcels = pd.read_parquet(p, columns=["FIPS", "PARCELID"])
        keys = set(df["FIPS"] + "|" + norm(df["PARCELID"]))
        pk = parcels["FIPS"].astype(str) + "|" + norm(parcels["PARCELID"])
        for fips, name in (("51003", "Albemarle"), ("51125", "Nelson")):
            m = parcels["FIPS"].astype(str) == fips
            print(f"  {name}: {pk[m].isin(keys).sum()}/{m.sum()} streamside parcels matched an owner")
    print(f"Wrote {out} ({len(df)} rows) — local only, gitignored.")


if __name__ == "__main__":
    main()
