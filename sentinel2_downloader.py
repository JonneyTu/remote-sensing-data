#!/usr/bin/env python3
"""Sentinel-2 downloader with search, progress and resume support.

This script uses Copernicus Data Space Ecosystem APIs.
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

CATALOG_URL = "https://catalogue.dataspace.copernicus.eu/resto/api/collections/Sentinel2/search.json"
TOKEN_URL = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
DOWNLOAD_URL_TEMPLATE = "https://download.dataspace.copernicus.eu/odata/v1/Products({product_id})/$value"
CHUNK_SIZE = 1024 * 1024


@dataclass
class Product:
    product_id: str
    title: str
    product_type: str
    cloud_cover: float | None
    start_time: str
    size: str | None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="搜索并下载 Sentinel-2 数据（支持进度显示与断点续传）"
    )
    parser.add_argument("--username", required=True, help="CDSE 用户名")
    parser.add_argument("--password", required=True, help="CDSE 密码")
    area_group = parser.add_mutually_exclusive_group(required=True)
    area_group.add_argument(
        "--bbox",
        help="区域范围: min_lon,min_lat,max_lon,max_lat（WGS84）",
    )
    area_group.add_argument(
        "--roi-file",
        help="区域文件路径，支持 .geojson/.json/.shp",
    )
    parser.add_argument("--start-date", required=True, help="开始日期: YYYY-MM-DD")
    parser.add_argument("--end-date", required=True, help="结束日期: YYYY-MM-DD")
    parser.add_argument(
        "--max-cloud",
        type=float,
        default=20,
        help="最大云量百分比（默认 20）",
    )
    parser.add_argument(
        "--level",
        choices=["L1C", "L2A"],
        default="L2A",
        help="数据级别（默认 L2A）",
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


def bbox_to_wkt_polygon(bbox: str) -> str:
    try:
        min_lon, min_lat, max_lon, max_lat = [float(v.strip()) for v in bbox.split(",")]
    except ValueError as err:
        raise ValueError("--bbox 必须是 min_lon,min_lat,max_lon,max_lat") from err

    if not (min_lon < max_lon and min_lat < max_lat):
        raise ValueError("--bbox 值无效，需满足 min < max")

    return (
        f"POLYGON(({min_lon} {min_lat},{max_lon} {min_lat},"
        f"{max_lon} {max_lat},{min_lon} {max_lat},{min_lon} {min_lat}))"
    )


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
    raise ValueError(f"仅支持 Polygon/MultiPolygon，当前类型: {gtype}")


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
        raise ValueError(f"仅支持 Polygon Shapefile，当前类型: {shape.shapeTypeName}")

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
        raise ValueError(f"区域文件不存在: {path}")

    suffix = path.suffix.lower()
    if suffix in {".geojson", ".json"}:
        return _geojson_file_to_wkt(path)
    if suffix == ".shp":
        return _shp_file_to_wkt(path)
    raise ValueError("--roi-file 仅支持 .geojson/.json/.shp")


def resolve_geometry(args: argparse.Namespace) -> str:
    if args.bbox:
        return bbox_to_wkt_polygon(args.bbox)
    return roi_file_to_wkt(args.roi_file)


def get_access_token(username: str, password: str, timeout: int) -> str:
    payload = {
        "grant_type": "password",
        "client_id": "cdse-public",
        "username": username,
        "password": password,
    }
    resp = requests.post(TOKEN_URL, data=payload, timeout=timeout)
    resp.raise_for_status()
    token = resp.json().get("access_token")
    if not token:
        raise RuntimeError("未获取到 access_token，请检查账号密码")
    return token


def search_products(args: argparse.Namespace) -> list[Product]:
    product_type = "S2MSI2A" if args.level == "L2A" else "S2MSI1C"
    geometry = resolve_geometry(args)

    params = {
        "maxRecords": args.max_records,
        "startDate": f"{validate_date(args.start_date)}T00:00:00Z",
        "completionDate": f"{validate_date(args.end_date)}T23:59:59Z",
        "cloudCover": f"[0,{args.max_cloud}]",
        "productType": product_type,
        "geometry": geometry,
        "sortParam": "startDate",
        "sortOrder": "descending",
    }

    print("\n[1/3] 正在搜索产品...")
    resp = requests.get(CATALOG_URL, params=params, timeout=args.timeout)
    resp.raise_for_status()
    payload = resp.json()

    features = payload.get("features", [])
    products: list[Product] = []
    for feature in features:
        props = feature.get("properties", {})
        products.append(
            Product(
                product_id=feature.get("id", ""),
                title=props.get("title", "unknown"),
                product_type=props.get("productType", "unknown"),
                cloud_cover=props.get("cloudCover"),
                start_time=props.get("startDate", "unknown"),
                size=props.get("services", {})
                .get("download", {})
                .get("size"),
            )
        )

    return products


def print_products(products: list[Product]) -> None:
    print(f"找到 {len(products)} 条记录:\n")
    if not products:
        return

    header = f"{'Idx':<4} {'Start Time':<22} {'Cloud%':<8} {'Type':<8} {'Size':<12} Title"
    print(header)
    print("-" * len(header))
    for idx, product in enumerate(products):
        cloud = f"{product.cloud_cover:.2f}" if product.cloud_cover is not None else "N/A"
        size = str(product.size) if product.size else "N/A"
        print(
            f"{idx:<4} {product.start_time:<22} {cloud:<8} "
            f"{product.product_type:<8} {size:<12} {product.title}"
        )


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
    file_name = f"{product.title}.zip"
    final_path = output_dir / file_name
    temp_path = output_dir / f"{file_name}.part"

    if final_path.exists() and final_path.stat().st_size > 0:
        print(f"文件已存在，跳过下载: {final_path}")
        return final_path

    headers = {"Authorization": f"Bearer {token}"}
    url = DOWNLOAD_URL_TEMPLATE.format(product_id=product.product_id)

    print("\n[3/3] 开始下载（支持断点续传）...")
    response, existing_size = _request_with_resume(url, headers, temp_path, timeout)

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
    print(f"下载完成: {final_path}")
    return final_path


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    try:
        products = search_products(args)
        print_products(products)

        if args.list_only:
            return 0

        if not products:
            print("没有可下载的数据。")
            return 0

        if args.download_index < 0 or args.download_index >= len(products):
            print("download-index 超出搜索结果范围。", file=sys.stderr)
            return 2

        print("\n[2/3] 正在获取下载令牌...")
        token = get_access_token(args.username, args.password, args.timeout)

        selected = products[args.download_index]
        print(f"准备下载: {selected.title}")
        download_product(token, selected, Path(args.output_dir), args.timeout)
        return 0
    except KeyboardInterrupt:
        print("\n用户中断。下次运行将自动断点续传。")
        return 130
    except Exception as err:
        print(f"错误: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
