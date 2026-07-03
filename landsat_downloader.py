#!/usr/bin/env python3
"""Landsat downloader with search, progress and resume support.

This script uses USGS EarthExplorer API for Landsat data.
Supports Landsat 8/9 OLI/TIRS Collection 2 Level-1 and Level-2 products.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests
from tqdm import tqdm

# USGS M2M API endpoints - Using the ERS API (new authentication system)
# Note: USGS migrated from EarthExplorer to ERS (EarthExplorer Resource System)
API_URL = "https://ers.cr.usgs.gov/api"
CHUNK_SIZE = 1024 * 1024


@dataclass
class Product:
    entity_id: str
    display_id: str
    title: str
    cloud_cover: float | None
    acquisition_date: str
    size: str | None
    product_type: str


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="搜索并下载 Landsat 数据（支持进度显示与断点续传）"
    )
    parser.add_argument("--username", required=True, help="USGS EarthExplorer 用户名")
    parser.add_argument("--password", required=True, help="USGS EarthExplorer 密码")
    area_group = parser.add_mutually_exclusive_group(required=True)
    area_group.add_argument(
        "--bbox",
        help="区域范围：min_lon,min_lat,max_lon,max_lat（WGS84）",
    )
    area_group.add_argument(
        "--roi-file",
        help="区域文件路径，支持 .geojson/.json/.shp",
    )
    parser.add_argument("--start-date", required=True, help="开始日期：YYYY-MM-DD")
    parser.add_argument("--end-date", required=True, help="结束日期：YYYY-MM-DD")
    parser.add_argument(
        "--max-cloud",
        type=float,
        default=20,
        help="最大云量百分比（默认 20）",
    )
    parser.add_argument(
        "--sensor",
        choices=["OLI_TIRS", "TM", "ETM", "MSS"],
        default="OLI_TIRS",
        help="传感器类型（默认 OLI_TIRS - Landsat 8/9）",
    )
    parser.add_argument(
        "--level",
        choices=["L1TP", "L2SP", "L1GT"],
        default="L1TP",
        help="数据级别（默认 L1TP）",
    )
    parser.add_argument(
        "--max-records",
        type=int,
        default=20,
        help="最多返回记录数（默认 20）",
    )
    parser.add_argument(
        "--output-dir",
        default="downloads",
        help="下载目录（默认 downloads）",
    )
    parser.add_argument(
        "--download-index",
        type=int,
        default=0,
        help="下载搜索结果中的第几个（默认 0）",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=60,
        help="网络请求超时秒数（默认 60）",
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="仅搜索并展示结果，不下载",
    )
    return parser


def validate_date(date_str: str) -> str:
    dt.datetime.strptime(date_str, "%Y-%m-%d")
    return date_str


def bbox_to_geojson(bbox: str) -> dict[str, Any]:
    try:
        min_lon, min_lat, max_lon, max_lat = [float(v.strip()) for v in bbox.split(",")]
    except ValueError as err:
        raise ValueError("--bbox 必须是 min_lon,min_lat,max_lon,max_lat") from err

    if not (min_lon < max_lon and min_lat < max_lat):
        raise ValueError("--bbox 值无效，需满足 min < max")

    return {
        "type": "Polygon",
        "coordinates": [[
            [min_lon, min_lat],
            [max_lon, min_lat],
            [max_lon, max_lat],
            [min_lon, max_lat],
            [min_lon, min_lat]
        ]]
    }


def _ring_to_wkt(ring: list[list[float]]) -> str:
    if len(ring) < 4:
        raise ValueError("Polygon ring 顶点数量不足")
    coords = [f"{pt[0]} {pt[1]}" for pt in ring]
    if coords[0] != coords[-1]:
        coords.append(coords[0])
    return f"({','.join(coords)})"


def _geometry_to_wkt(geometry: dict[str, Any]) -> str:
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    if not gtype or coords is None:
        raise ValueError("GeoJSON geometry 不完整")

    if gtype == "Polygon":
        rings = [_ring_to_wkt(ring) for ring in coords]
        return f"POLYGON({','.join(rings)})"
    if gtype == "MultiPolygon":
        polygons = []
        for polygon in coords:
            rings = [_ring_to_wkt(ring) for ring in polygon]
            polygons.append(f"({','.join(rings)})")
        return f"MULTIPOLYGON({','.join(polygons)})"
    raise ValueError(f"仅支持 Polygon/MultiPolygon，当前类型：{gtype}")


def _geojson_file_to_wkt(path: Path) -> str:
    data = json.loads(path.read_text(encoding="utf-8"))
    dtype = data.get("type")

    if dtype == "FeatureCollection":
        features = data.get("features", [])
        if not features:
            raise ValueError("GeoJSON FeatureCollection 为空")
        geometry = features[0].get("geometry")
    elif dtype == "Feature":
        geometry = data.get("geometry")
    else:
        geometry = data

    if not geometry:
        raise ValueError("GeoJSON 中未找到 geometry")
    return _geometry_to_wkt(geometry)


def _shp_file_to_wkt(path: Path) -> str:
    try:
        import shapefile  # type: ignore
    except ModuleNotFoundError as err:
        raise RuntimeError(
            "读取 .shp 需要安装 pyshp（pip install pyshp）"
        ) from err

    reader = shapefile.Reader(str(path))
    shapes = reader.shapes()
    if not shapes:
        raise ValueError("Shapefile 中没有几何对象")

    shape = shapes[0]
    if shape.shapeTypeName not in {"POLYGON", "POLYGONZ", "POLYGONM"}:
        raise ValueError(f"仅支持 Polygon Shapefile，当前类型：{shape.shapeTypeName}")

    points = shape.points
    parts = list(shape.parts) + [len(points)]
    rings: list[list[list[float]]] = []
    for i in range(len(parts) - 1):
        ring_points = points[parts[i] : parts[i + 1]]
        rings.append([[p[0], p[1]] for p in ring_points])

    if not rings:
        raise ValueError("Shapefile Polygon 为空")

    return f"POLYGON({','.join(_ring_to_wkt(ring) for ring in rings)})"


def roi_file_to_wkt(roi_file: str) -> str:
    path = Path(roi_file)
    if not path.exists():
        raise ValueError(f"区域文件不存在：{path}")

    suffix = path.suffix.lower()
    if suffix in {".geojson", ".json"}:
        return _geojson_file_to_wkt(path)
    if suffix == ".shp":
        return _shp_file_to_wkt(path)
    raise ValueError("--roi-file 仅支持 .geojson/.json/.shp")


def resolve_geometry(args: argparse.Namespace) -> dict[str, Any]:
    if args.bbox:
        return bbox_to_geojson(args.bbox)
    # For ROI file, we need to read and parse it
    path = Path(args.roi_file)
    data = json.loads(path.read_text(encoding="utf-8"))
    dtype = data.get("type")

    if dtype == "FeatureCollection":
        features = data.get("features", [])
        if not features:
            raise ValueError("GeoJSON FeatureCollection 为空")
        return features[0].get("geometry", {})
    elif dtype == "Feature":
        return data.get("geometry", {})
    else:
        return data


def login(username: str, password: str, timeout: int) -> str:
    """Login to USGS M2M API and return session token."""
    url = f"{API_URL}/api/json/stable/login"
    payload = {"username": username, "password": password}
    
    print("[Auth] 正在登录 USGS EarthExplorer...")
    resp = requests.post(url, json=payload, timeout=timeout)
    resp.raise_for_status()
    
    result = resp.json()
    if result.get("success"):
        return result["data"]
    raise RuntimeError(f"登录失败：{result.get('error', 'Unknown error')}")


def logout(token: str, timeout: int) -> None:
    """Logout from USGS M2M API."""
    url = f"{API_URL}/api/json/stable/logout"
    headers = {"X-Auth-Token": token}
    try:
        requests.post(url, headers=headers, timeout=timeout)
    except Exception:
        pass  # Ignore logout errors


def get_dataset_name(sensor: str, level: str) -> str:
    """Map sensor and level to USGS dataset name."""
    datasets = {
        ("OLI_TIRS", "L1TP"): "landsat_ot_c2_l1",
        ("OLI_TIRS", "L2SP"): "landsat_ot_c2_l2",
        ("OLI_TIRS", "L1GT"): "landsat_ot_c2_l1",
        ("TM", "L1TP"): "landsat_tm_c2_l1",
        ("TM", "L2SP"): "landsat_tm_c2_l2",
        ("ETM", "L1TP"): "landsat_etm_c2_l1",
        ("ETM", "L2SP"): "landsat_etm_c2_l2",
        ("MSS", "L1TP"): "landsat_mss_c2_l1",
    }
    return datasets.get((sensor, level), "landsat_ot_c2_l1")


def search_products(args: argparse.Namespace, token: str) -> list[Product]:
    """Search for Landsat products."""
    url = f"{API_URL}/api/json/stable/scene-search"
    headers = {"X-Auth-Token": token}
    
    dataset_name = get_dataset_name(args.sensor, args.level)
    geometry = resolve_geometry(args)
    
    # Build spatial filter
    spatial_filter = {
        "filterType": "mbr",
        "lowerLeft": {
            "latitude": geometry["coordinates"][0][0][1],
            "longitude": geometry["coordinates"][0][0][0]
        },
        "upperRight": {
            "latitude": geometry["coordinates"][0][2][1],
            "longitude": geometry["coordinates"][0][2][0]
        }
    }
    
    # Build temporal filter
    start_date = validate_date(args.start_date)
    end_date = validate_date(args.end_date)
    
    # Build filters
    filters = [
        {"filterId": "cloud_cover", "value": f"{args.max_cloud}"},
        {"filterId": "acquisition_date", "value": {"start": start_date, "end": end_date}}
    ]
    
    payload = {
        "datasetName": dataset_name,
        "maxResults": args.max_records,
        "startingNumber": 1,
        "sortOrder": "DESC",
        "metadataFilter": {
            "filterType": "value",
            "filterId": "cloud_cover",
            "value": f"0-{args.max_cloud}"
        },
        "temporalFilter": {
            "start": start_date,
            "end": end_date
        },
        "spatialFilter": spatial_filter
    }
    
    print("\n[1/3] 正在搜索产品...")
    print(f"数据集：{dataset_name}")
    print(f"时间范围：{start_date} 至 {end_date}")
    print(f"最大云量：{args.max_cloud}%")
    
    resp = requests.post(url, json=payload, headers=headers, timeout=args.timeout)
    resp.raise_for_status()
    
    result = resp.json()
    if not result.get("success"):
        raise RuntimeError(f"搜索失败：{result.get('error', 'Unknown error')}")
    
    results = result.get("data", {}).get("results", [])
    products: list[Product] = []
    
    for item in results:
        entity_id = item.get("entityId", "")
        display_id = item.get("displayId", "")
        metadata = item.get("metadata", [])
        
        # Extract metadata values
        cloud_cover = None
        acquisition_date = "unknown"
        size = None
        
        for meta in metadata:
            if meta.get("fieldName") == "Cloud Cover":
                cloud_cover = float(meta["value"]) if meta["value"] else None
            elif meta.get("fieldName") == "Acquisition Date":
                acquisition_date = meta["value"]
            elif meta.get("fieldName") == "File Size":
                size = meta["value"]
        
        products.append(
            Product(
                entity_id=entity_id,
                display_id=display_id,
                title=display_id,
                cloud_cover=cloud_cover,
                acquisition_date=acquisition_date,
                size=size,
                product_type=dataset_name
            )
        )
    
    return products


def print_products(products: list[Product]) -> None:
    print(f"\n找到 {len(products)} 条记录:\n")
    if not products:
        return
    
    header = f"{'Idx':<4} {'Acquisition Date':<20} {'Cloud%':<8} {'Size':<12} Display ID"
    print(header)
    print("-" * len(header))
    for idx, product in enumerate(products):
        cloud = f"{product.cloud_cover:.2f}" if product.cloud_cover is not None else "N/A"
        size = str(product.size) if product.size else "N/A"
        print(
            f"{idx:<4} {product.acquisition_date:<20} {cloud:<8} "
            f"{size:<12} {product.display_id}"
        )


def get_download_url(token: str, entity_id: str, timeout: int) -> str:
    """Get download URL for a product."""
    url = f"{API_URL}/api/json/stable/download-option"
    headers = {"X-Auth-Token": token}
    
    payload = {
        "entityId": entity_id,
        "datasetName": "landsat_ot_c2_l1"  # Generic dataset for download
    }
    
    resp = requests.post(url, json=payload, headers=headers, timeout=timeout)
    resp.raise_for_status()
    
    result = resp.json()
    if not result.get("success"):
        raise RuntimeError(f"获取下载链接失败：{result.get('error', 'Unknown error')}")
    
    options = result.get("data", [])
    if not options:
        raise RuntimeError("未找到下载选项")
    
    # Get the first available download option
    return options[0]["url"]


def _request_with_resume(
    url: str,
    headers: dict[str, str],
    temp_path: Path,
    timeout: int,
) -> tuple[requests.Response, int]:
    downloaded_bytes = temp_path.stat().st_size if temp_path.exists() else 0
    req_headers = dict(headers)
    if downloaded_bytes > 0:
        req_headers["Range"] = f"bytes={downloaded_bytes}-"

    response = requests.get(url, headers=req_headers, stream=True, timeout=timeout)

    if downloaded_bytes > 0 and response.status_code == 200:
        temp_path.unlink(missing_ok=True)
        downloaded_bytes = 0

    response.raise_for_status()
    return response, downloaded_bytes


def download_product(
    token: str,
    product: Product,
    output_dir: Path,
    timeout: int,
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    file_name = f"{product.title}.tar.gz"
    final_path = output_dir / file_name
    temp_path = output_dir / f"{file_name}.part"

    if final_path.exists() and final_path.stat().st_size > 0:
        print(f"文件已存在，跳过下载：{final_path}")
        return final_path

    headers = {"X-Auth-Token": token}
    
    print("\n[3/3] 获取下载链接...")
    download_url = get_download_url(token, product.entity_id, timeout)
    print(f"下载链接已获取")
    
    print("\n[4/4] 开始下载（支持断点续传）...")
    response, existing_size = _request_with_resume(download_url, headers, temp_path, timeout)

    total_size = response.headers.get("Content-Length")
    if total_size is not None:
        total_bytes = int(total_size) + existing_size
    else:
        total_bytes = None

    mode = "ab" if existing_size > 0 else "wb"
    with temp_path.open(mode) as file_obj, tqdm(
        total=total_bytes,
        initial=existing_size,
        unit="B",
        unit_scale=True,
        unit_divisor=1024,
        desc=file_name,
    ) as progress:
        for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
            if chunk:
                file_obj.write(chunk)
                progress.update(len(chunk))

    temp_path.rename(final_path)
    print(f"下载完成：{final_path}")
    return final_path


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    token = None
    try:
        # Login
        token = login(args.username, args.password, args.timeout)
        
        # Search
        products = search_products(args, token)
        print_products(products)

        if args.list_only:
            return 0

        if not products:
            print("没有可下载的数据。")
            return 0

        if args.download_index < 0 or args.download_index >= len(products):
            print("download-index 超出搜索结果范围。", file=sys.stderr)
            return 2

        selected = products[args.download_index]
        print(f"\n准备下载：{selected.title}")
        
        # Download
        download_product(token, selected, Path(args.output_dir), args.timeout)
        return 0
        
    except KeyboardInterrupt:
        print("\n用户中断。下次运行将自动断点续传。")
        return 130
    except Exception as err:
        print(f"错误：{err}", file=sys.stderr)
        return 1
    finally:
        if token:
            logout(token, args.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
