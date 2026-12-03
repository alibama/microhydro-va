"""Micro-hydro site screening on the NHDPlus V2 network.

Method
------
1. Every NHDPlus flowline is cut into short pieces (default 250 m). Each piece
   gets an upstream/downstream elevation (linear along the reach between the
   NHDPlus smoothed max/min elevations) and an intake flow scaled by drainage
   area (flow grows from the reach's top to its outlet).
2. Every piece's upstream end is tried as an intake. We walk downstream through
   the network for up to `max_penstock_m`; gross head is the elevation drop over
   that run.
3. Design flow = diversion fraction x (mean-annual flow, or the driest month's
   flow for a "firm" rating). Net head = gross head x (1 - friction loss).
   P [kW] = 9.81 x eta x Q [m3/s] x H_net [m].
4. Annual energy uses the 12 EROM monthly flows: each month runs at
   min(design flow, diversion fraction x that month's flow).
5. Overlapping candidates are de-duplicated greedily (best site first; any
   candidate sharing a piece with an already chosen site is dropped), so each
   stretch of stream is claimed by one site.
6. Parcels crossed by each site's intake->powerhouse run are found, along with
   the length of run and head that fall inside each parcel, so you can see what
   a single landowner could develop on their own.
"""
from __future__ import annotations

import math

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString
from shapely.ops import linemerge, substring

UTM = 32617  # UTM 17N, metres
CFS_TO_CMS = 0.0283168
MONTH_HOURS = np.array([31, 28.25, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]) * 24
MONTHS = [f"qe_{m:02d}" for m in range(1, 13)]


def build_pieces(flowlines: gpd.GeoDataFrame, piece_m: float = 250.0) -> gpd.GeoDataFrame:
    """Split flowlines into ~piece_m pieces with elevation + flow attributes."""
    fl = flowlines.to_crs(UTM)
    fl = fl[(fl["qe_ma"] > 0) & (fl["maxelevsmo"] > 0) & (fl["minelevsmo"] > 0)]
    fl = fl[fl["ftype"].isin(["StreamRiver", "ArtificialPath", "Connector", "CanalDitch"])]
    # Minor divergences (divergence==2) carry a fraction of flow we can't
    # attribute reliably; keep the main path only.
    fl = fl[fl["divergence"] != 2]

    rows = []
    for r in fl.itertuples(index=False):
        geom = r.geometry
        if geom.geom_type == "MultiLineString":
            geom = linemerge(geom)
            if geom.geom_type != "LineString":
                continue
        L = geom.length
        if L <= 0:
            continue
        n = max(1, math.ceil(L / piece_m))
        z_top, z_bot = r.maxelevsmo / 100.0, r.minelevsmo / 100.0
        tot = r.totdasqkm or 0.0
        local = min(r.areasqkm or 0.0, tot)
        months = np.array([getattr(r, m) for m in MONTHS], dtype=float)
        for k in range(n):
            t0, t1 = k / n, (k + 1) / n
            # drainage area (hence flow) at the upstream end of this piece
            da_frac = ((tot - local * (1 - t0)) / tot) if tot > 0 else 0.0
            rows.append({
                "pid": f"{r.comid}_{k}",
                "comid": r.comid,
                "k": k,
                "n": n,
                "hydroseq": r.hydroseq,
                "dnhydroseq": r.dnhydroseq,
                "name": (r.gnis_name or "").strip() or "(unnamed tributary)",
                "order": r.streamorde,
                "len_m": L / n,
                "z0": z_top - (z_top - z_bot) * t0,
                "z1": z_top - (z_top - z_bot) * t1,
                "q_ma": r.qe_ma * CFS_TO_CMS * da_frac,
                "q_min": months.min() * CFS_TO_CMS * da_frac,
                **{m: v * CFS_TO_CMS * da_frac for m, v in zip(MONTHS, months)},
                "geometry": substring(geom, t0, t1, normalized=True),
            })
    pieces = gpd.GeoDataFrame(rows, crs=UTM)

    # downstream pointer: next piece on same reach, else first piece of the
    # reach whose hydroseq == this reach's dnhydroseq
    first_by_hs = pieces[pieces["k"] == 0].set_index("hydroseq")["pid"].to_dict()
    nxt = []
    for p in pieces.itertuples(index=False):
        if p.k + 1 < p.n:
            nxt.append(f"{p.comid}_{p.k + 1}")
        else:
            nxt.append(first_by_hs.get(p.dnhydroseq))
    pieces["next"] = nxt
    return pieces.set_index("pid", drop=False)


def find_sites(
    pieces: gpd.GeoDataFrame,
    study_area_utm,
    *,
    max_penstock_m: float,
    efficiency: float,
    divert_frac: float,
    head_loss: float,
    flow_basis: str,  # "mean" | "firm"
    min_kw: float,
    min_head_m: float,
    max_kw: float | None = None,
) -> gpd.GeoDataFrame:
    z0 = pieces["z0"].to_dict()
    z1 = pieces["z1"].to_dict()
    ln = pieces["len_m"].to_dict()
    nxt = pieces["next"].to_dict()

    in_area = pieces.geometry.apply(lambda g: g.coords[0]).pipe(
        lambda s: gpd.GeoSeries(gpd.points_from_xy([c[0] for c in s], [c[1] for c in s]), index=s.index, crs=UTM)
    ).within(study_area_utm)

    qbase = pieces["q_ma"] if flow_basis == "mean" else pieces["q_min"]
    qd = divert_frac * qbase
    k = 9.81 * efficiency * (1 - head_loss)
    # Upper bound on power from each intake (head can't exceed the drop to the
    # lowest point reachable) -- used to skip hopeless intakes cheaply.
    candidates = pieces.index[in_area & (qd * k * 1.0 > 0)]

    out = []
    for pid in candidates:
        q = qd[pid]
        # quick reject: even 25% grade over the full run can't reach min_kw
        if k * q * min(max_penstock_m * 0.25, 600) < min_kw:
            continue
        path, used, cur, z_end = [], 0.0, pid, z0[pid]
        while cur is not None and used < max_penstock_m:
            seg = ln[cur]
            if used + seg <= max_penstock_m:
                path.append((cur, 1.0))
                used += seg
                z_end = z1[cur]
                cur = nxt.get(cur)
            else:
                f = (max_penstock_m - used) / seg
                path.append((cur, f))
                z_end = z0[cur] - (z0[cur] - z1[cur]) * f
                used = max_penstock_m
        head = z0[pid] - z_end
        if head < min_head_m:
            continue
        kw = k * q * head
        if kw < min_kw:
            continue
        out.append((pid, path, used, head, kw))

    if not out:
        return gpd.GeoDataFrame(columns=["site_id", "geometry"], geometry="geometry", crs=UTM)

    # Greedy de-duplication: best first, no shared pieces.
    out.sort(key=lambda r: -r[4])
    taken: set[str] = set()
    sites = []
    for pid, path, used, head, kw in out:
        ids = [p for p, _ in path]
        if any(p in taken for p in ids):
            continue
        if max_kw is not None and kw > max_kw:
            # still claims its stretch so smaller sub-sites aren't double-counted
            taken.update(ids)
            continue
        taken.update(ids)
        sites.append((pid, path, used, head, kw))

    geoms = pieces.geometry.to_dict()
    recs = []
    for i, (pid, path, used, head, kw) in enumerate(sites, 1):
        parts = []
        for p, f in path:
            g = geoms[p]
            parts.append(g if f >= 1.0 else substring(g, 0, f, normalized=True))
        coords = []
        for g in parts:
            c = list(g.coords)
            coords.extend(c if not coords else c[1:] if coords[-1] == c[0] else c)
        line = LineString(coords)
        q_design = qd[pid]
        months = np.array([pieces.at[pid, m] for m in MONTHS])
        q_run = np.minimum(q_design, divert_frac * months)
        mwh = float((k * q_run * head * MONTH_HOURS).sum() / 1000.0)
        recs.append({
            "site_id": i,
            "stream": pieces.at[pid, "name"],
            "stream_order": int(pieces.at[pid, "order"]),
            "kw": round(kw, 1),
            "gross_head_m": round(head, 1),
            "gross_head_ft": round(head * 3.2808, 0),
            "penstock_m": round(used, 0),
            "design_flow_cfs": round(q_design / CFS_TO_CMS, 1),
            "stream_mean_flow_cfs": round(pieces.at[pid, "q_ma"] / CFS_TO_CMS, 1),
            "driest_month_flow_cfs": round(pieces.at[pid, "q_min"] / CFS_TO_CMS, 1),
            "annual_mwh": round(mwh, 0),
            "capacity_factor": round(mwh * 1000 / (kw * 8766), 2) if kw > 0 else 0,
            "intake_elev_m": round(z0[pid], 0),
            "path_pieces": [(p, f) for p, f in path],
            "q_design_cms": q_design,
            "geometry": line,
        })
    return gpd.GeoDataFrame(recs, crs=UTM)


def site_parcels(
    sites: gpd.GeoDataFrame,
    pieces: gpd.GeoDataFrame,
    parcels_utm: gpd.GeoDataFrame,
    *,
    efficiency: float,
    head_loss: float,
) -> gpd.GeoDataFrame:
    """Parcels crossed by each site's run, with run length / head inside each."""
    if sites.empty:
        return parcels_utm.iloc[0:0].assign(site_id=[], run_m=[], head_m=[], parcel_kw=[])
    k = 9.81 * efficiency * (1 - head_loss)
    sidx = parcels_utm.sindex
    recs = []
    for s in sites.itertuples(index=False):
        hits = sidx.query(s.geometry, predicate="intersects")
        if len(hits) == 0:
            continue
        cand = parcels_utm.iloc[hits]
        for pi, prow in cand.iterrows():
            poly = prow.geometry
            run = head = 0.0
            for p, f in s.path_pieces:
                g = pieces.at[p, "geometry"]
                if f < 1.0:
                    g = substring(g, 0, f, normalized=True)
                if not g.intersects(poly):
                    continue
                frac = g.intersection(poly).length / g.length if g.length else 0
                run += g.length * frac
                head += (pieces.at[p, "z0"] - pieces.at[p, "z1"]) * f * frac
            if run < 1:
                continue
            recs.append({
                "site_id": s.site_id,
                "stream": s.stream,
                "site_kw": s.kw,
                "parcel_idx": pi,
                "LOCALITY": prow["LOCALITY"],
                "PARCELID": prow["PARCELID"],
                "acres": round(poly.area / 4046.86, 1),
                "run_m": round(run, 0),
                "share_of_run": round(run / s.penstock_m, 2) if s.penstock_m else 0,
                "head_m": round(head, 1),
                "parcel_kw": round(k * s.q_design_cms * head, 1),
            })
    df = pd.DataFrame(recs)
    if df.empty:
        return gpd.GeoDataFrame(df, geometry=[], crs=UTM)
    return gpd.GeoDataFrame(df, geometry=parcels_utm.loc[df["parcel_idx"]].geometry.values, crs=UTM)
