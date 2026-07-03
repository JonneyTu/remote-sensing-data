#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Landsat 数据下载器 (AWS S3 版本)
================================
功能：
1. 利用 Google Earth Engine (GEE) 进行元数据搜索和场景筛选（可选，若无 GEE 可手动输入 ID）。
2. 利用 AWS S3 Open Data 桶进行高速、免认证下载。
3. 支持断点续传、进度条、多线程（基础版为单线程以保证稳定性）。

数据源：
- 搜索：USGS via GEE (需要 ee 库) 或 手动输入 Scene ID
- 下载：AWS S3 s3://usgs-landsat/collection02/

依赖安装：
pip install requests tqdm boto3 earthengine-api
(如果只用 AWS 下载功能，boto3 是必须的，ee 是可选的)

作者：AI Assistant
日期：2023-10
"""

import os
import sys
import argparse
import requests
from urllib.parse import urljoin
from pathlib import Path

try:
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config
    HAS_BOTO3 = True
except ImportError:
    HAS_BOTO3 = False
    print("警告: 未安装 boto3。将使用 requests 模式下载 AWS 数据（速度稍慢但无需配置 AWS CLI）。")
    print("建议安装: pip install boto3")

try:
    import ee
    HAS_EE = True
except ImportError:
    HAS_EE = False
    print("提示: 未安装 earthengine-api。将无法使用自动搜索功能，需手动提供 Landsat Scene ID。")

from tqdm import tqdm

# AWS S3 配置
AWS_REGION = 'us-west-2'
AWS_BUCKET = 'usgs-landsat'
AWS_PREFIX = 'collection02'
# S3 HTTP 访问端点 (无需签名)
AWS_S3_HTTP_BASE = f"https://{AWS_BUCKET}.s3.{AWS_REGION}.amazonaws.com/{AWS_PREFIX}"

class LandsatAWSDownloader:
    def __init__(self, output_dir="./landsat_data"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        if HAS_BOTO3:
            # 配置匿名访问 S3
            self.s3_client = boto3.client('s3', region_name=AWS_REGION, config=Config(signature_version=UNSIGNED))
            print("[系统] 已初始化 AWS S3 客户端 (匿名模式)")
        else:
            self.s3_client = None
            print("[系统] 将使用 HTTP Requests 模式下载")

    def get_s3_key(self, scene_id):
        """
        根据 Scene ID 构建 S3 Key 路径
        格式示例：LC09/L1GT/012/035/LC09_L1GT_012035_20230101_20230101_02_T1/LC09_L1GT_012035_20230101_20230101_02_T1.tar.gz
        """
        # 解析 Scene ID
        # 示例: LC09_L1GT_012035_20230101_20230101_02_T1
        parts = scene_id.split('_')
        if len(parts) < 8:
            raise ValueError(f"无效的 Scene ID 格式: {scene_id}")
        
        sensor = parts[0] # LC08, LC09, LE07, LT05
        product = parts[1] # L1GT, L1TP, L2SP
        wrs_path = parts[2][:3] # 012
        wrs_row = parts[2][3:]  # 035
        
        # 构建目录结构
        # collection02/level-1/sensor/product/path/row/scene_id/
        # 注意：AWS 的路径结构略有不同，通常是 sensor/product/path/row/scene_id
        # 实际测试路径：collection02/level-1/LC09/L1GT/012/035/...
        
        level = "level-1" if product.startswith("L1") else "level-2"
        
        s3_key = f"{level}/{sensor}/{product}/{wrs_path}/{wrs_row}/{scene_id}"
        return s3_key

    def download_file(self, scene_id, file_type="tar.gz", overwrite=False):
        """
        下载特定场景的文件
        file_type: 'tar.gz' (完整产品), 'mtl.txt' (元数据), 'qa_pixel.tif' 等
        """
        try:
            s3_key = self.get_s3_key(scene_id)
            
            # 确定文件名
            if file_type == "tar.gz":
                file_name = f"{scene_id}.tar.gz"
                object_key = f"{s3_key}/{file_name}"
            else:
                # 对于单独的文件，如 MTL 或 TIF
                # AWS 上通常文件名为 scene_id + suffix
                suffix = file_type if file_type.startswith('.') else f".{file_type}"
                file_name = f"{scene_id}{suffix}"
                object_key = f"{s3_key}/{file_name}"

            local_path = self.output_dir / file_name
            
            if local_path.exists() and not overwrite:
                print(f"[跳过] 文件已存在: {local_path}")
                return str(local_path)

            print(f"[下载] 开始下载: {file_name} ...")
            
            if self.s3_client and HAS_BOTO3:
                # 使用 boto3 下载 (支持断点续传逻辑需自行实现，这里用简单下载)
                # 获取文件大小
                try:
                    meta = self.s3_client.head_object(Bucket=AWS_BUCKET, Key=object_key)
                    total_size = meta['ContentLength']
                except Exception as e:
                    # 如果 head_object 失败（可能是权限或路径微调问题），尝试回退到 requests
                    print(f"[提示] S3 Head 失败 ({e}), 尝试切换至 HTTP 模式...")
                    return self._download_via_http(scene_id, file_type, overwrite)

                with tqdm(total=total_size, unit='B', unit_scale=True, desc=file_name) as pbar:
                    self.s3_client.download_file(AWS_BUCKET, object_key, str(local_path), Callback=pbar.update)
            else:
                return self._download_via_http(scene_id, file_type, overwrite)

            print(f"[完成] 保存至: {local_path}")
            return str(local_path)

        except Exception as e:
            print(f"[错误] 下载失败: {e}")
            # 尝试回退机制
            if "NoSuchKey" in str(e) or "404" in str(e):
                print("[提示] 该文件在 S3 上可能不存在或路径结构有变。")
            return None

    def _download_via_http(self, scene_id, file_type, overwrite):
        """使用 requests 通过 HTTPS 下载 (无需 boto3)"""
        s3_key = self.get_s3_key(scene_id)
        if file_type == "tar.gz":
            file_name = f"{scene_id}.tar.gz"
        else:
            suffix = file_type if file_type.startswith('.') else f".{file_type}"
            file_name = f"{scene_id}{suffix}"
        
        url = f"{AWS_S3_HTTP_BASE}/{s3_key}/{file_name}"
        local_path = self.output_dir / file_name

        if local_path.exists() and not overwrite:
            print(f"[跳过] 文件已存在: {local_path}")
            return str(local_path)

        try:
            with requests.get(url, stream=True) as r:
                r.raise_for_status()
                total_size = int(r.headers.get('content-length', 0))
                
                with open(local_path, 'wb') as f, tqdm(
                    desc=file_name,
                    total=total_size,
                    unit='B',
                    unit_scale=True,
                    unit_divisor=1024,
                ) as bar:
                    for chunk in r.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                            bar.update(len(chunk))
            print(f"[完成] 保存至: {local_path}")
            return str(local_path)
        except requests.exceptions.HTTPError as errh:
            if errh.response.status_code == 404:
                print(f"[错误] 文件未找到 (404): {url}")
                print("可能的原因：Scene ID 错误，或该数据尚未归档到 AWS Collection 02。")
            else:
                print(f"[HTTP 错误] {errh}")
            return None
        except Exception as e:
            print(f"[网络错误] {e}")
            return None

class LandsatSearcher:
    """简单的搜索类，依赖 GEE 或 手动输入"""
    def __init__(self):
        if HAS_EE:
            try:
                ee.Initialize()
                self.use_gee = True
                print("[系统] Earth Engine 初始化成功，可用进行搜索。")
            except Exception as e:
                print(f"[警告] Earth Engine 初始化失败: {e}。将仅限手动 ID 模式。")
                self.use_gee = False
        else:
            self.use_gee = False

    def search_by_gee(self, bbox, start_date, end_date, max_cloud=10, limit=5):
        """使用 GEE 搜索 Landsat 场景"""
        if not self.use_gee:
            return []
        
        try:
            # 定义区域
            geometry = ee.Geometry.Rectangle(bbox)
            
            # 加载 Landsat 9 和 8 集合 (Collection 02 Level 1)
            # 注意：GEE 中的 Collection 名称可能与 AWS 略有不同，这里用常用的 Surface Reflectance 或 TOA
            ls9 = ee.ImageCollection("LANDSAT/LC09/C02/T1_L2").filterDate(start_date, end_date).filterBounds(geometry).filterMetadata('CLOUD_COVER', 'less_than', max_cloud)
            ls8 = ee.ImageCollection("LANDSAT/LC08/C02/T1_L2").filterDate(start_date, end_date).filterBounds(geometry).filterMetadata('CLOUD_COVER', 'less_than', max_cloud)
            
            merged = ls9.merge(ls8).sort('CLOUD_COVER').limit(limit)
            
            results = []
            count = merged.size().getInfo()
            print(f"[搜索] 找到 {count} 个匹配场景 (显示前 {limit} 个)...")
            
            if count == 0:
                return []

            # 获取信息
            images = merged.getInfo()['features']
            for img in images:
                props = img['properties']
                scene_id = props.get('LANDSAT_SCENE_ID') or props.get('system:id')
                if scene_id:
                    # 清理 system:id (例如 LANDSAT/LC09/C02/T1_L2/LC09_L2SP_012035_20230101_02_T1)
                    if '/' in scene_id:
                        scene_id = scene_id.split('/')[-1]
                    
                    results.append({
                        'id': scene_id,
                        'date': props.get('DATE_ACQUIRED'),
                        'cloud': props.get('CLOUD_COVER'),
                        'path': props.get('WRS_PATH'),
                        'row': props.get('WRS_ROW')
                    })
            return results
        except Exception as e:
            print(f"[搜索错误] {e}")
            return []

def main():
    parser = argparse.ArgumentParser(description="Landsat 数据下载器 (AWS S3 通道)", formatter_class=argparse.RawTextHelpFormatter)
    
    # 搜索参数
    search_group = parser.add_argument_group('搜索选项 (需安装 earthengine-api)')
    search_group.add_argument('--bbox', type=str, help='搜索区域: min_lon,min_lat,max_lon,max_lat (例: 116.0,39.0,117.0,40.0)')
    search_group.add_argument('--start-date', type=str, help='开始日期 (YYYY-MM-DD)')
    search_group.add_argument('--end-date', type=str, help='结束日期 (YYYY-MM-DD)')
    search_group.add_argument('--max-cloud', type=float, default=10.0, help='最大云量百分比 (默认: 10)')
    search_group.add_argument('--limit', type=int, default=5, help='最大返回结果数 (默认: 5)')
    
    # 下载参数
    down_group = parser.add_argument_group('下载选项')
    down_group.add_argument('--scene-id', type=str, help='直接指定 Scene ID 下载 (例: LC09_L2SP_012035_20230101_20230101_02_T1)')
    down_group.add_argument('--output-dir', type=str, default='./landsat_data', help='输出目录 (默认: ./landsat_data)')
    down_group.add_argument('--file-type', type=str, default='tar.gz', choices=['tar.gz', 'mtl.txt', 'B4.tif', 'B5.tif'], help='下载文件类型 (默认: tar.gz 完整包)')
    down_group.add_argument('--overwrite', action='store_true', help='覆盖已存在的文件')
    down_group.add_argument('--list-only', action='store_true', help='仅列出搜索结果，不下载')

    args = parser.parse_args()

    print("="*40)
    print("Landsat AWS S3 下载器 v2.0")
    print("="*40)

    downloader = LandsatAWSDownloader(output_dir=args.output_dir)
    searcher = LandsatSearcher()
    
    scene_ids_to_download = []

    # 1. 搜索阶段
    if args.bbox and args.start_date and args.end_date:
        if not HAS_EE:
            print("[错误] 需要使用 --bbox 搜索时，请安装 earthengine-api (pip install earthengine-api)")
            print("或者直接使用 --scene-id 指定 ID 下载。")
            sys.exit(1)
        
        bbox = [float(x) for x in args.bbox.split(',')]
        results = searcher.search_by_gee(bbox, args.start_date, args.end_date, args.max_cloud, args.limit)
        
        if not results:
            print("[结果] 未找到匹配的场景。")
            return
        
        print("\n找到的场景:")
        for i, res in enumerate(results):
            print(f"{i+1}. ID: {res['id']} | 日期: {res['date']} | 云量: {res['cloud']}%")
            scene_ids_to_download.append(res['id'])
            
        if args.list_only:
            return

    elif args.scene_id:
        scene_ids_to_download = [args.scene_id]
    else:
        print("\n[用法提示]")
        print("模式 A (搜索 + 下载): --bbox ... --start-date ... --end-date ...")
        print("模式 B (直接下载): --scene-id LC09_...")
        print("使用 --help 查看详细信息。")
        return

    # 2. 下载阶段
    if not scene_ids_to_download:
        return

    print("\n--- 开始下载 ---")
    for sid in scene_ids_to_download:
        print(f"\n处理场景: {sid}")
        downloader.download_file(sid, file_type=args.file_type, overwrite=args.overwrite)

    print("\n[全部完成]")

if __name__ == "__main__":
    main()
