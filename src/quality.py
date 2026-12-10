"""Data quality of the dry-season composites: which scenes, how many clear dates, how much was masked.

Everything here is computed from what the composite actually used: the STAC items of
each season, the per-scene log of `s2.composite` (SCL counts inside the area) and the
number of clear dates per pixel.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import xarray as xr

from . import s2

GROUPS = ["clear"] + list(s2.SCL_GROUPS)


def scenes_table(season: int, items, log: pd.DataFrame) -> pd.DataFrame:
    """One row per scene: ID, date, tile, catalogue cloud cover and SCL shares inside the area."""
    meta = s2.items_table(items)[["id", "mgrs_tile", "cloud_cover_%", "processing_baseline"]]
    out = meta.merge(log, on="id", how="left")
    out.insert(0, "season", season)
    # keep the asset that failed, not the transport details of the error
    out["status"] = out["status"].str.replace(r"^(error: \S+?):? HTTP.*$", r"\1", regex=True)
    px = out["aoi_px"].replace(0, np.nan)
    for g in GROUPS:
        out[f"aoi_{g}_%"] = (100 * out[f"aoi_{g}_px"] / px).round(1)
    keep = ["season", "id", "date", "acquisition", "mgrs_tile", "cloud_cover_%", "processing_baseline",
            "status", "offset_applied_dn", "aoi_px"] + [f"aoi_{g}_px" for g in GROUPS] + [f"aoi_{g}_%" for g in GROUPS]
    return out[[c for c in keep if c in out.columns]]


def season_row(season: int, scenes: pd.DataFrame, ds: xr.Dataset, months: list[int]) -> dict:
    """Summary of one season: dates, scenes, masked share and clear dates per pixel."""
    ok = scenes[scenes["status"] == "ok"]
    px = ok["aoi_px"].sum()
    n = ds["n_clear"].values
    n = n[np.isfinite(n)]
    row = {
        "season": season,
        "months": "-".join(str(m) for m in (months[0], months[-1])),
        "first_date": str(scenes["date"].min()),
        "last_date": str(scenes["date"].max()),
        "scenes": len(scenes),
        "scenes_read": len(ok),
        "acquisition_dates": int(ds.attrs.get("dates", 0)),
    }
    for g in GROUPS:
        row[f"{g}_%"] = round(100 * ok[f"aoi_{g}_px"].sum() / px, 1) if px else np.nan
    row.update({
        "clear_dates_median": float(np.median(n)),
        "clear_dates_min": int(n.min()),
        "area_lt_3_clear_dates_%": round(100 * float((n < 3).mean()), 2),
        "area_no_clear_date_%": round(100 * float((n == 0).mean()), 2),
    })
    return row
