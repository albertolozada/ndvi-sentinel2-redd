"""Quality report and animation of the dry-season NDVI series, 2019-2025.

For every dry season it rebuilds the 100 m composite of the notebook (section 10)
and writes:

  outputs/tables/dry_season_scenes.csv    every scene used: ID, date, tile, catalogue
                                          cloud cover and SCL shares inside the park
  outputs/tables/dry_season_quality.csv   per season: dates, scenes, masked share by
                                          SCL group and clear dates per pixel
  outputs/maps/ndvi_seasons.gif           normalised NDVI, one frame per season

Each season is cached in data/cache, so the script can be stopped and run again.

Usage:  python scripts/quality_report.py
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from PIL import Image  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import quality, s2, sources  # noqa: E402
from terrio.rio.enums import Resampling  # noqa: E402

DRY_MONTHS = [12, 1, 2, 3]
MAX_CLOUD = 60
REF_NDVI = 0.7
WATER_CLASS = 80


def season(year: int) -> str:
    return f"{year - 1}-12-01/{year}-03-31"


def load_aoi() -> gpd.GeoDataFrame:
    for path in (ROOT / "data" / "aoi.geojson", ROOT / "data" / "sample" / "aoi_tinigua_runap.geojson"):
        if path.exists():
            return gpd.read_file(path).to_crs("EPSG:4326")
    raise SystemExit("No boundary found: run the notebook once or keep data/sample.")


def read_worldcover(aoi, grid):
    out = None
    for url in sources.worldcover_urls(aoi.total_bounds):
        part = s2.read_to_grid(url, grid, Resampling.mode)
        if part is not None:
            out = part if out is None else out.fillna(part)
    return s2.mask_to_aoi(out, aoi, grid)


def frame(ndvi: np.ndarray, extent, year: int, row: dict, ha_low: float) -> Image.Image:
    fig, ax = plt.subplots(figsize=(6.4, 5.4), dpi=100)
    fig.subplots_adjust(left=0.02, right=0.98, top=0.93, bottom=0.12)
    im = ax.imshow(ndvi, extent=extent, cmap="YlGn", vmin=0.3, vmax=0.9, interpolation="nearest")
    ax.set_axis_off()
    ax.set_title(f"Tinigua National Natural Park, dry season {year - 1}-{year}", fontsize=12, loc="left")
    cb = fig.colorbar(im, ax=ax, shrink=0.7, pad=0.01)
    cb.set_label("Normalised NDVI (median of clear dates)", fontsize=9)
    fig.text(0.02, 0.06, f"{row['acquisition_dates']} acquisition dates, median {row['clear_dates_median']:.0f} clear "
             f"dates per pixel, {row['clear_%']:.0f} % of observations clear", fontsize=8.5, color="#333333")
    fig.text(0.02, 0.03, f"Normalised NDVI below 0.5: {ha_low:,.0f} ha. Sentinel-2 L2A, 100 m grid, EPSG:32618.",
             fontsize=8.5, color="#666666")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    plt.close(fig)
    return Image.open(buf).convert("RGB")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=int, nargs="+", default=list(range(2019, 2026)))
    ap.add_argument("--res", type=float, default=100)
    args = ap.parse_args()

    cache = ROOT / "data" / "cache"
    tables, maps = ROOT / "outputs" / "tables", ROOT / "outputs" / "maps"
    for d in (cache, tables, maps):
        d.mkdir(parents=True, exist_ok=True)

    aoi = load_aoi()
    crs = aoi.estimate_utm_crs().to_string()
    grid = s2.make_grid(aoi, crs, args.res)
    bbox = tuple(aoi.total_bounds)

    ndvi, scenes, rows = {}, [], []
    for year in args.years:
        npz, csv = cache / f"season_{year}.npz", cache / f"season_{year}_scenes.csv"
        if npz.exists() and csv.exists():
            d = np.load(npz)
            ds = s2._empty(grid).to_dataset(name="ndvi")
            ds["ndvi"].values[:] = d["ndvi"]
            ds["n_clear"] = ds["ndvi"].copy(data=d["n_clear"])
            ds.attrs["dates"] = int(d["dates"])
            table = pd.read_csv(csv)
        else:
            items = s2.search_items(bbox, season(year), MAX_CLOUD, DRY_MONTHS)
            ds, log = s2.composite(items, grid, aoi, verbose=False)
            table = quality.scenes_table(year, items, log)
            np.savez_compressed(npz, ndvi=ds["ndvi"].values, n_clear=ds["n_clear"].values, dates=ds.attrs["dates"])
            table.to_csv(csv, index=False)
        ndvi[year] = ds
        scenes.append(table)
        rows.append(quality.season_row(year, table, ds, DRY_MONTHS))
        print(year, f"{rows[-1]['scenes']} scenes, {rows[-1]['acquisition_dates']} dates, "
              f"clear {rows[-1]['clear_%']} %", flush=True)

    scenes_df = pd.concat(scenes, ignore_index=True)
    quality_df = pd.DataFrame(rows)
    scenes_df.to_csv(tables / "dry_season_scenes.csv", index=False)

    # normalisation with the forest that stays above REF_NDVI in every season (as in the notebook)
    wc = read_worldcover(aoi, grid)
    reference = s2.stable_forest([ds.ndvi for ds in ndvi.values()], wc, min_ndvi=REF_NDVI)
    refs = {y: s2.reference_ndvi(ds.ndvi, reference) for y, ds in ndvi.items()}
    target = float(np.median(list(refs.values())))
    quality_df["reference_ndvi_raw"] = [round(refs[y], 3) for y in quality_df["season"]]
    quality_df.to_csv(tables / "dry_season_quality.csv", index=False)

    b = grid.bounds
    extent = (b[0], b[2], b[1], b[3])
    frames = []
    for row in quality_df.to_dict("records"):
        y = row["season"]
        norm = (ndvi[y].ndvi - (refs[y] - target)).values
        low = np.isfinite(norm) & (norm < 0.5) & (wc.values != WATER_CLASS)
        frames.append(frame(norm, extent, y, row, float(low.sum()) * grid.pixel_area_ha))
    palette = frames[len(frames) // 2].quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    pal = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
    gif = maps / "ndvi_seasons.gif"
    pal[0].save(gif, save_all=True, append_images=pal[1:], duration=[1400] * (len(pal) - 1) + [3000], loop=0,
                optimize=True)
    print(quality_df.to_string(index=False))
    print(f"{gif} ({gif.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
