#!/usr/bin/env python3
"""Landsat 数据下载器 - 使用 Google Earth Engine API.

由于 USGS M2M API 已迁移至新的认证系统，本脚本使用 Google Earth Engine 
作为替代方案来搜索和下载 Landsat 数据。

注意：使用前需要注册 Google Earth Engine 账号并认证。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

try:
    import ee
except ImportError:
    print("错误：需要安装 earthengine-api (pip install earthengine-api)")
    sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="使用 Google Earth Engine 搜索 Landsat 数据"
    )
    area_group = parser.add_mutually_exclusive_group(required=True)
    area_group.add_argument(
        "--bbox",
        help="区域范围：min_lon,min_lat,max_lon,max_lat（WGS84）",
    )
    area_group.add_argument(
        "--roi-file",
        help="区域文件路径，支持 .geojson/.json",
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
        "--collection",
        choices=["LANDSAT/LC09/C02/T1_L2", "LANDSAT/LC08/C02/T1_L2", 
                 "LANDSAT/LE07/C02/T1_L2", "LANDSAT/LT05/C02/T1_L2"],
        default="LANDSAT/LC09/C02/T1_L2",
        help="Landsat 集合（默认 LANDSAT/LC09/C02/T1_L2）",
    )
    parser.add_argument(
        "--max-records",
        type=int,
        default=20,
        help="最多返回记录数（默认 20）",
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="仅搜索并展示结果，不下载",
    )
    return parser


def bbox_to_geometry(bbox: str) -> ee.Geometry:
    """将 bbox 字符串转换为 EE Geometry."""
    try:
        min_lon, min_lat, max_lon, max_lat = [float(v.strip()) for v in bbox.split(",")]
    except ValueError as err:
        raise ValueError("--bbox 必须是 min_lon,min_lat,max_lon,max_lat") from err

    if not (min_lon < max_lon and min_lat < max_lat):
        raise ValueError("--bbox 值无效，需满足 min < max")

    return ee.Geometry.Rectangle([min_lon, min_lat, max_lon, max_lat])


def load_roi_file(path: Path) -> ee.Geometry:
    """从 GeoJSON 文件加载几何对象."""
    import json
    
    data = json.loads(path.read_text(encoding="utf-8"))
    
    if data.get("type") == "FeatureCollection":
        features = data.get("features", [])
        if not features:
            raise ValueError("GeoJSON FeatureCollection 为空")
        coords = features[0]["geometry"]["coordinates"]
    elif data.get("type") == "Feature":
        coords = data["geometry"]["coordinates"]
    else:
        coords = data["coordinates"]
    
    # 简单处理：取第一个多边形的边界框
    flat_coords = []
    for coord in coords[0]:
        flat_coords.extend(coord)
    
    lons = [c[0] for c in coords[0]]
    lats = [c[1] for c in coords[0]]
    return ee.Geometry.Rectangle([min(lons), min(lats), max(lons), max(lats)])


def initialize_ee():
    """初始化 Earth Engine."""
    print("[Init] 正在初始化 Earth Engine...")
    try:
        ee.Initialize(opt_url='https://earthengine-highvolume.googleapis.com')
        print("[Init] Earth Engine 初始化成功")
    except ee.EEException as e:
        print(f"[Init] 自动认证失败，请先运行: earthengine authenticate")
        print(f"错误：{e}")
        sys.exit(1)


def search_landsat(args: argparse.Namespace) -> list[dict[str, Any]]:
    """搜索 Landsat 影像."""
    initialize_ee()
    
    # 创建几何对象
    if args.bbox:
        geometry = bbox_to_geometry(args.bbox)
    else:
        geometry = load_roi_file(Path(args.roi_file))
    
    # 创建影像集合
    collection = ee.ImageCollection(args.collection)
    
    # 应用过滤器
    collection = (
        collection
        .filterDate(args.start_date, args.end_date)
        .filterBounds(geometry)
        .filter(ee.Filter.lt('CLOUD_COVER', args.max_cloud))
        .sort('CLOUD_COVER', True)  # 云量低的在前
        .limit(args.max_records)
    )
    
    print(f"\n[Search] 正在搜索 Landsat 数据...")
    print(f"集合：{args.collection}")
    print(f"时间范围：{args.start_date} 至 {args.end_date}")
    print(f"最大云量：{args.max_cloud}%")
    print(f"区域：{geometry.bounds().getInfo()['coordinates']}")
    
    # 获取影像信息
    images_info = collection.getInfo()
    features = images_info.get('features', [])
    
    results = []
    for feature in features:
        props = feature.get('properties', {})
        results.append({
            'id': feature.get('id', ''),
            'system_id': props.get('system:id', ''),
            'acquisition_date': props.get('DATE_ACQUIRED', 'N/A'),
            'cloud_cover': props.get('CLOUD_COVER', -1),
            'sensor': props.get('SATELLITE', 'N/A'),
            'wrs_path': props.get('WRS_PATH', -1),
            'wrs_row': props.get('WRS_ROW', -1),
        })
    
    return results


def print_results(results: list[dict[str, Any]]) -> None:
    """打印搜索结果."""
    print(f"\n找到 {len(results)} 条记录:\n")
    if not results:
        print("没有找到符合条件的 Landsat 影像。")
        print("建议：扩大时间范围、提高云量阈值或更换区域。")
        return
    
    header = f"{'Idx':<4} {'System ID':<45} {'Date':<12} {'Cloud%':<8} {'Path/Row'}"
    print(header)
    print("-" * len(header))
    for idx, img in enumerate(results):
        path_row = f"{img['wrs_path']:03d}/{img['wrs_row']:03d}" if img['wrs_path'] != -1 else "N/A"
        cloud = f"{img['cloud_cover']:.1f}" if img['cloud_cover'] >= 0 else "N/A"
        print(
            f"{idx:<4} {img['system_id']:<45} {img['acquisition_date']:<12} "
            f"{cloud:<8} {path_row}"
        )


def get_download_info(image_id: str) -> dict[str, str]:
    """获取影像的下载信息."""
    image = ee.Image(image_id)
    
    # 获取下载 URL（需要权限）
    try:
        url = image.getDownloadURL({
            'scale': 30,
            'region': image.geometry(),
            'crs': 'EPSG:4326'
        })
        return {'download_url': url}
    except ee.EEException as e:
        return {'error': str(e)}


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    try:
        # 搜索
        results = search_landsat(args)
        print_results(results)

        if args.list_only or not results:
            return 0

        # 提示用户选择
        print("\n提示：Earth Engine 主要用于在线分析，直接下载大区域数据有限制。")
        print("如需批量下载原始数据，建议使用:")
        print("  1. USGS EarthExplorer 网站：https://earthexplorer.usgs.gov/")
        print("  2. Google Earth Engine Code Editor 导出")
        print("  3. 考虑使用 landsatxplore 等第三方工具")
        
        return 0
        
    except KeyboardInterrupt:
        print("\n用户中断。")
        return 130
    except Exception as err:
        print(f"错误：{err}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
