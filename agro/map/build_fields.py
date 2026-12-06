"""The contours of the map of the interface: one open-data field of 60-100 ha in the district of every F-NNN.

    make map-fields NASA=<folder of the ZIPs> ADMIN=<folder of ua_admin>      # -> data/map/*.geojson

The fields of the company have no geometry in this project (their ids are invented, F-001 ... F-138; the data know
only the district). The map puts every field on a real field of an open data set, in its district, so that the
map looks like the real thing: the link is conventional, the contour is not the field of the company, and the page
says so. Nothing of the company goes into the geometry.

Sources (downloaded by hand, not in the repository):
  - field boundaries of Ukraine 2023, NASA Harvest (Sadeh et al. 2025, "National-scale in-season field boundaries
    of Ukraine using remote sensing"), CC BY 4.0: one ZIP per oblast, https://data.harvestportal.org (the 11 oblasts
    of SLUG below);
  - districts before 2020 and oblasts, OCHA / DNVP Kartohrafiia, CC BY 3.0 IGO (ADMIN_2, ADMIN_1):
    https://github.com/justinelliotmeyers/official_ukraine_administrative_boundary_shapefile
Output, in data/map/ (small: the page loads it): fields.geojson (one contour per field, only field_id),
neighbors.geojson (the other fields of the set within --neighbors-km, each with `near` = the nearest field of the
company, so the API sends a user only the neighbours of his own fields), oblasts.geojson (the borders).

The choice is deterministic: the candidates of a district are sorted by their position, and the field takes the
candidate number sha256(field_id) mod n, skipping the ones already taken. The same data give the same contours.
Needs geopandas and pyogrio (requirements-map.txt); the service does not.
"""

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio

EQUAL_AREA = "EPSG:3035"            # LAEA Europe: areas in m2
SLUG = {"Вінницька область": "vinnytsa", "Житомирська область": "zhytomyr", "Київська область": "kyiv",
        "Кіровоградська область": "kirovohrad", "Полтавська область": "poltava", "Сумська область": "sumy",
        "Тернопільська область": "ternopil", "Харківська область": "kharkiv",
        "Хмельницька область": "khmelnytskyi", "Черкаська область": "cherkasy",
        "Чернігівська область": "chernihiv"}


def layer_path(zip_path: Path) -> str:
    """The vector file inside the ZIP (a shapefile or a GeoPackage, maybe in a folder), as a path for GDAL."""
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n.lower().endswith((".shp", ".gpkg", ".geojson", ".parquet"))]
    if len(names) != 1:
        sys.exit(f"{zip_path.name}: expected one vector file inside, found {names}")
    return f"/vsizip/{zip_path}/{names[0]}"


def districts(admin: Path) -> gpd.GeoDataFrame:
    d = gpd.read_file(admin / "ADMIN_2.shp", encoding="utf-8")
    d = d[d["CODENAME"].str.strip() == "район"].copy()
    d["Region"] = d["NAME_OBL"].str.strip()
    d["District"] = d["NAME_UA"].str.strip() + " район"
    return d[["Region", "District", "geometry"]].to_crs(EQUAL_AREA)


def candidates(path: str, area: gpd.GeoDataFrame, lo: float, hi: float) -> gpd.GeoDataFrame:
    """The fields of one oblast file inside the given districts, with their area in ha, read only in their bbox."""
    crs = pyogrio.read_info(path)["crs"]
    bbox = tuple(area.to_crs(crs).total_bounds)
    g = pyogrio.read_dataframe(path, bbox=bbox, columns=[])
    if g.crs is None:
        sys.exit(f"{path}: no CRS")
    g = g[g.geometry.notna()].to_crs(EQUAL_AREA)
    g["geometry"] = g.geometry.make_valid()
    g = g[g.geom_type.isin(["Polygon", "MultiPolygon"])]
    g["area_ha"] = g.geometry.area / 1e4
    g["px"] = g.geometry.representative_point().x.round(0)
    g["py"] = g.geometry.representative_point().y.round(0)
    pts = gpd.GeoDataFrame(g[["px", "py"]], geometry=gpd.points_from_xy(g.px, g.py), crs=EQUAL_AREA)
    joined = gpd.sjoin(pts, area[["District", "geometry"]], predicate="within", how="inner")
    g = g.loc[joined.index.unique()].copy()
    g["District"] = joined.groupby(level=0)["District"].first()
    g["in_range"] = g.area_ha.between(lo, hi)
    return g


def pick(field_id: str, pool: pd.DataFrame, taken: set) -> int | None:
    free = [i for i in pool.sort_values(["px", "py"]).index if i not in taken]
    if not free:
        return None
    return free[int(hashlib.sha256(field_id.encode()).hexdigest(), 16) % len(free)]


def write(g: gpd.GeoDataFrame, path: Path, tol: float) -> None:
    g = g.copy()
    g["geometry"] = g.geometry.simplify(tol, preserve_topology=True)
    g = g.to_crs("EPSG:4326")
    data = json.loads(g.to_json(drop_id=True))
    for f in data["features"]:                 # 5 decimals = about 1 m: enough for a map, smaller files
        f["geometry"] = json.loads(json.dumps(f["geometry"]), parse_float=lambda s: round(float(s), 5))
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--fields", type=Path, required=True)
    a.add_argument("--admin", type=Path, required=True)
    a.add_argument("--zips", type=Path, required=True)
    a.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[2] / "data" / "map")
    a.add_argument("--min-ha", type=float, default=60)
    a.add_argument("--max-ha", type=float, default=100)
    a.add_argument("--neighbors-km", type=float, default=1.5)
    a.add_argument("--simplify-m", type=float, default=5)
    a.add_argument("--neighbors-simplify-m", type=float, default=10)
    args = a.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    fields = pd.read_parquet(args.fields)[["field_id", "Region", "District"]].sort_values("field_id")
    dist = districts(args.admin)
    missing = set(map(tuple, fields[["Region", "District"]].values)) - set(map(tuple, dist[["Region", "District"]].values))
    if missing:
        sys.exit(f"districts not in ADMIN_2: {sorted(missing)}")

    chosen, around = [], []
    print(f"{'oblast':24} {'fields':>6} {'in districts':>12} {'60-100 ha':>9}")
    for region, fs in fields.groupby("Region"):
        zp = args.zips / f"{SLUG[region]}_field_boundaries_2023.zip"
        if not zp.exists():
            sys.exit(f"no file {zp}")
        area = dist[(dist.Region == region) & dist.District.isin(fs.District)]
        g = candidates(layer_path(zp), area, args.min_ha, args.max_ha)
        print(f"{region:24} {len(fs):6} {len(g):12} {int(g.in_range.sum()):9}")
        taken: set = set()
        for fid, district in fs[["field_id", "District"]].values:
            pool = g[(g.District == district) & g.in_range]
            i = pick(fid, pool, taken)
            if i is None:
                sys.exit(f"{fid}: no free field of {args.min_ha:.0f}-{args.max_ha:.0f} ha in {district}")
            taken.add(i)
            chosen.append({"field_id": fid, "geometry": g.at[i, "geometry"], "area_ha": float(g.at[i, "area_ha"])})
        mine = gpd.GeoDataFrame(chosen[-len(fs):], crs=EQUAL_AREA)[["field_id", "geometry"]]
        near = g.loc[g.geometry.intersects(mine.buffer(args.neighbors_km * 1000).union_all()) & ~g.index.isin(taken),
                     ["geometry"]]
        near = gpd.sjoin_nearest(near, mine, how="left")[["field_id", "geometry"]].rename(columns={"field_id": "near"})
        around.append(near[~near.index.duplicated()])

    fields_gdf = gpd.GeoDataFrame(chosen, crs=EQUAL_AREA)
    areas = fields_gdf.pop("area_ha")                  # checked here, not published: it is the area of an open-data field
    overlap = gpd.sjoin(fields_gdf, fields_gdf, predicate="overlaps")
    if len(overlap):
        sys.exit(f"overlapping contours: {overlap.field_id_left.tolist()}")
    write(fields_gdf, args.out / "fields.geojson", args.simplify_m)
    write(gpd.GeoDataFrame(pd.concat(around), crs=EQUAL_AREA), args.out / "neighbors.geojson", args.neighbors_simplify_m)
    obl = gpd.read_file(args.admin / "ADMIN_1.shp", encoding="utf-8").to_crs(EQUAL_AREA)
    obl = obl.assign(name=obl["NAME_UA"].str.strip())[["name", "geometry"]]
    write(obl, args.out / "oblasts.geojson", 500)

    print(f"\nfields: {len(fields_gdf)}, area {areas.min():.1f}-{areas.max():.1f} ha; "
          f"neighbors: {sum(len(x) for x in around)}")
    for n in ("fields.geojson", "neighbors.geojson", "oblasts.geojson"):
        print(f"{n:18} {(args.out / n).stat().st_size / 1e6:6.2f} MB")


if __name__ == "__main__":
    main()
